// Approvals (06 6.4): candidate files of PPT knowledge links, grouped by
// decision. Track A auto links have no candidate file and are not listed here;
// they are unlinked from the Workspace related-slides panel (06 6.2).

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ClipboardCheck, Sparkles } from 'lucide-react'
import { useId, useState } from 'react'
import { useSearchParams } from 'react-router'
import { listApprovals } from '@/api/approvals'
import { keys } from '@/api/keys'
import type { ApprovalCounts, ApprovalListParams, Candidate, Decision } from '@/api/types'
import { CandidateList } from '@/components/approvals/CandidateList'
import { CandidateReview } from '@/components/approvals/CandidateReview'
import { useDecks } from '@/components/approvals/decks'
import { SuggestDialog } from '@/components/approvals/SuggestDialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass } from '@/components/common/styles'
import { Tabs, type TabItem } from '@/components/common/Tabs'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'

type DecisionTab = Decision | 'all'

const DECISION_TABS: readonly DecisionTab[] = ['pending', 'approved', 'rejected', 'all']
/** 06 6.4: the list is read 50 at a time. */
export const APPROVALS_PAGE_SIZE = 50
const SEARCH_DELAY_MS = 250
/** 03 5.2, 5.4. */
const LINK_METHODS = ['explicit_link', 'direct_quote', 'llm_inferred'] as const

function decisionTab(value: string | null): DecisionTab {
  return DECISION_TABS.find((tab) => tab === value) ?? 'pending'
}

function tabCount(counts: ApprovalCounts | undefined, tab: DecisionTab): number | undefined {
  if (counts === undefined) return undefined
  return tab === 'all' ? counts.pending + counts.approved + counts.rejected : counts[tab]
}

/** The candidate to show after `path` was decided: the next row, else the previous one. */
export function nextCandidate(items: readonly Candidate[], path: string): string | null {
  const index = items.findIndex((item) => item.path === path)
  if (index === -1) return null
  return items[index + 1]?.path ?? items[index - 1]?.path ?? null
}

export function Component() {
  const t = useT()
  const gates = useFeatureGates()
  const filterId = useId()
  const [params, setParams] = useSearchParams()
  const decision = decisionTab(params.get('decision'))
  const sourcePath = params.get('source_path') ?? ''
  const selected = params.get('path')

  const [invalidated, setInvalidated] = useState(false)
  const [linkMethod, setLinkMethod] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [suggestOpen, setSuggestOpen] = useState(false)
  const q = useDebouncedValue(search.trim(), SEARCH_DELAY_MS)

  const listParams: ApprovalListParams = {
    decision,
    limit: APPROVALS_PAGE_SIZE,
    offset,
    ...(invalidated ? { invalidated: true } : {}),
    ...(linkMethod === '' ? {} : { link_method: linkMethod }),
    ...(sourcePath === '' ? {} : { source_path: sourcePath }),
    ...(q === '' ? {} : { q }),
  }
  const list = useQuery({
    queryKey: keys.approvals(listParams),
    queryFn: ({ signal }) => listApprovals(listParams, signal),
    placeholderData: keepPreviousData,
  })
  const decks = useDecks()

  const updateParams = (patch: Record<string, string | null>): void => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        for (const [key, value] of Object.entries(patch)) {
          if (value === null || value === '') next.delete(key)
          else next.set(key, value)
        }
        return next
      },
      { replace: true },
    )
  }

  const counts = list.data?.counts
  const tabs: TabItem[] = DECISION_TABS.map((tab) => ({
    id: tab,
    label: t(
      tab === 'pending'
        ? 'approvals.decisionPending'
        : tab === 'approved'
          ? 'approvals.decisionApproved'
          : tab === 'rejected'
            ? 'approvals.decisionRejected'
            : 'approvals.decisionAll',
    ),
    badge: tabCount(counts, tab),
  }))

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0

  return (
    <section className="flex h-full min-h-0 flex-col gap-4 p-6">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="flex-1 text-xl font-semibold">{t('approvals.title')}</h1>
        {gates.suggest !== null && (
          <p id={`${filterId}-suggest`} className="max-w-md text-xs text-muted">
            {gates.suggest}
          </p>
        )}
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={gates.suggest !== null}
          title={gates.suggest ?? undefined}
          aria-describedby={gates.suggest === null ? undefined : `${filterId}-suggest`}
          onClick={() => setSuggestOpen(true)}
        >
          <Sparkles size={14} aria-hidden="true" />
          {t('approvals.suggest')}
        </button>
      </header>

      <Tabs
        label={t('approvals.decisionTabs')}
        items={tabs}
        value={decision}
        onChange={(id) => {
          setOffset(0)
          updateParams({ decision: id })
        }}
        className="flex min-h-0 flex-1 flex-col"
        panelClassName="flex min-h-0 flex-1 flex-col gap-3 pt-3 lg:flex-row"
      >
        <div className="flex w-full shrink-0 flex-col gap-3 lg:w-80">
          <fieldset className="flex flex-col gap-2">
            <legend className="sr-only">{t('approvals.filters')}</legend>
            <input
              type="search"
              className={inputClass}
              placeholder={t('approvals.search')}
              aria-label={t('approvals.search')}
              value={search}
              onChange={(event) => {
                setOffset(0)
                setSearch(event.target.value)
              }}
            />
            <div className="flex gap-2">
              <select
                className={inputClass}
                aria-label={t('approvals.linkMethod')}
                value={linkMethod}
                onChange={(event) => {
                  setOffset(0)
                  setLinkMethod(event.target.value)
                }}
              >
                <option value="">{t('approvals.linkMethodAll')}</option>
                {LINK_METHODS.map((method) => (
                  <option key={method} value={method}>
                    {method}
                  </option>
                ))}
              </select>
              <select
                className={inputClass}
                aria-label={t('approvals.deck')}
                value={sourcePath}
                onChange={(event) => {
                  setOffset(0)
                  updateParams({ source_path: event.target.value })
                }}
              >
                <option value="">{t('approvals.deckAll')}</option>
                {sourcePath !== '' && !(decks.data ?? []).some((deck) => deck.sourcePath === sourcePath) && (
                  <option value={sourcePath}>{sourcePath}</option>
                )}
                {(decks.data ?? []).map((deck) => (
                  <option key={deck.path} value={deck.sourcePath}>
                    {deck.title}
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={invalidated}
                onChange={(event) => {
                  setOffset(0)
                  setInvalidated(event.target.checked)
                }}
              />
              {t('approvals.includeInvalidated', { count: counts?.invalidated ?? 0 })}
            </label>
          </fieldset>

          <div className="min-h-0 flex-1 overflow-auto">
            {list.isPending ? (
              <div className="h-40 animate-pulse rounded-md bg-surface-alt" aria-busy="true" />
            ) : list.isError ? (
              <ErrorPanel error={list.error} onRetry={() => void list.refetch()} />
            ) : items.length === 0 ? (
              <EmptyState icon={ClipboardCheck} title={t('approvals.empty')} description={t('approvals.emptyHint')} />
            ) : (
              <CandidateList
                items={items}
                selected={selected}
                showDecision={decision === 'all'}
                onSelect={(path) => updateParams({ path })}
              />
            )}
          </div>

          {total > APPROVALS_PAGE_SIZE && (
            <nav className="flex items-center gap-2 text-xs text-muted">
              <button
                type="button"
                className={buttonClass.ghost}
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - APPROVALS_PAGE_SIZE))}
              >
                {t('approvals.previous')}
              </button>
              <span className="flex-1 text-center">
                {t('approvals.page', {
                  from: offset + 1,
                  to: Math.min(offset + APPROVALS_PAGE_SIZE, total),
                  total,
                })}
              </span>
              <button
                type="button"
                className={buttonClass.ghost}
                disabled={offset + APPROVALS_PAGE_SIZE >= total}
                onClick={() => setOffset(offset + APPROVALS_PAGE_SIZE)}
              >
                {t('approvals.next')}
              </button>
            </nav>
          )}
        </div>

        <div className="min-h-0 min-w-0 flex-1 overflow-auto">
          {selected === null ? (
            <EmptyState title={t('approvals.chooseCandidate')} />
          ) : (
            <CandidateReview
              key={selected}
              path={selected}
              onDecided={(candidate) => updateParams({ path: nextCandidate(items, candidate.path) })}
            />
          )}
        </div>
      </Tabs>

      <SuggestDialog open={suggestOpen} onClose={() => setSuggestOpen(false)} />
    </section>
  )
}
