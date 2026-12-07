import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { Fragment, useState } from 'react'
import { getGuardrailAuditLog, getGuardrailRules } from '@/api/guardrails'
import { keys } from '@/api/keys'
import type { AuditLogParams, AuditRecord, AuditResult, GuardrailRules, WriteOrigin } from '@/api/types'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, iconButtonClass, inputClass, toneClass } from '@/components/common/styles'
import { JsonView } from '@/components/settings/JsonView'
import { useLanguage, useT, type Language } from '@/i18n'
import { settingsTableClass } from '@/components/settings/styles'

export const AUDIT_RESULTS: readonly AuditResult[] = [
  'allowed',
  'denied',
  'blocked',
  'batch_committed',
  'batch_commit_failed',
  'snapshot_failed',
  'rollback',
  'stale_lock_removed',
]
export const AUDIT_ORIGINS: readonly WriteOrigin[] = ['human_edit', 'human_triggered', 'agent']

/** describe() blocks drawn first, in this order (02 3.4); other keys follow as they come. */
const KNOWN_BLOCKS = ['read_only_roots', 'classes', 'protected_classes'] as const

function formatTime(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'medium' }).format(date)
}

/** 06 6.8 guardrails tab: the effective policy and the audit log, read-only. */
export function GuardrailsTab() {
  return (
    <div className="flex flex-col gap-6">
      <RulesView />
      <AuditLogView />
    </div>
  )
}

function RulesView() {
  const t = useT()
  const rules = useQuery({ queryKey: keys.guardrailRules(), queryFn: ({ signal }) => getGuardrailRules(signal) })
  if (rules.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (rules.isError) return <ErrorPanel error={rules.error} onRetry={() => void rules.refetch()} />
  return <Rules data={rules.data} />
}

function Rules({ data }: { data: GuardrailRules }) {
  const t = useT()
  const titles: Record<(typeof KNOWN_BLOCKS)[number], string> = {
    read_only_roots: t('settings.readOnlyRoots'),
    classes: t('settings.classes'),
    protected_classes: t('settings.protectedClasses'),
  }
  const others = Object.fromEntries(
    Object.entries(data.rules).filter(([key]) => !(KNOWN_BLOCKS as readonly string[]).includes(key)),
  )
  return (
    <section aria-label={t('settings.policy')} className="flex flex-col gap-4">
      <p
        className={`rounded-md border px-3 py-2 text-sm ${data.policy === 'ok' ? toneClass.success : toneClass.critical}`}
        role="status"
      >
        <span className="font-medium">{t('settings.policy')}: </span>
        {data.policy === 'ok' ? t('settings.policyOk') : t('settings.policyError')}
      </p>
      {data.load_error !== null && (
        <div className="text-sm">
          <p className="font-medium">{t('settings.loadError')}</p>
          <pre className="mt-1 overflow-auto rounded-md border border-border bg-surface-alt p-2 font-mono text-xs whitespace-pre-wrap">
            {data.load_error}
          </pre>
        </div>
      )}
      {Object.keys(data.rules).length === 0 && <EmptyState title={t('settings.rulesEmpty')} />}
      {KNOWN_BLOCKS.map((key) =>
        data.rules[key] === undefined ? null : (
          <div key={key} className="flex flex-col gap-1">
            <h3 className="text-sm font-semibold">{titles[key]}</h3>
            <JsonView value={data.rules[key]} />
          </div>
        ),
      )}
      {Object.keys(others).length > 0 && (
        <div className="flex flex-col gap-1">
          <h3 className="text-sm font-semibold">{t('settings.otherRules')}</h3>
          <JsonView value={others} />
        </div>
      )}
    </section>
  )
}

function AuditLogView() {
  const t = useT()
  const [result, setResult] = useState<AuditResult | ''>('')
  const [origin, setOrigin] = useState<WriteOrigin | ''>('')
  const filters: AuditLogParams = {}
  if (result !== '') filters.result = result
  if (origin !== '') filters.origin = origin
  const log = useInfiniteQuery({
    queryKey: keys.guardrailAuditLog(filters),
    queryFn: ({ pageParam, signal }) =>
      getGuardrailAuditLog(pageParam === undefined ? filters : { ...filters, before_seq: pageParam }, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => page.next_before_seq ?? undefined,
  })
  const records = log.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <section aria-labelledby="settings-audit-log" className="flex flex-col gap-3">
      <h3 id="settings-audit-log" className="text-base font-semibold">
        {t('settings.auditLog')}
      </h3>
      <div className="flex flex-wrap gap-3 text-sm">
        <label className="flex items-center gap-2">
          {t('settings.filterResult')}
          <select
            className={`${inputClass} w-48`}
            value={result}
            onChange={(event) => setResult(event.target.value as AuditResult | '')}
          >
            <option value="">{t('settings.filterAll')}</option>
            {AUDIT_RESULTS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2">
          {t('settings.filterOrigin')}
          <select
            className={`${inputClass} w-48`}
            value={origin}
            onChange={(event) => setOrigin(event.target.value as WriteOrigin | '')}
          >
            <option value="">{t('settings.filterAll')}</option>
            {AUDIT_ORIGINS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
      </div>
      {log.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {log.isError && <ErrorPanel error={log.error} onRetry={() => void log.refetch()} />}
      {log.isSuccess && records.length === 0 && <EmptyState title={t('settings.auditEmpty')} />}
      {records.length > 0 && (
        <div className="overflow-auto rounded-md border border-border">
          <table className={`${settingsTableClass} w-full text-xs`}>
            <thead>
              <tr>
                <td />
                <th scope="col">{t('settings.colTime')}</th>
                <th scope="col">{t('settings.colResult')}</th>
                <th scope="col">{t('settings.colOrigin')}</th>
                <th scope="col">{t('settings.colOriginDetail')}</th>
                <th scope="col">{t('settings.colOp')}</th>
                <th scope="col">{t('settings.colPath')}</th>
                <th scope="col">{t('settings.colRule')}</th>
                <th scope="col">{t('settings.colCode')}</th>
                <th scope="col">{t('settings.colCommit')}</th>
              </tr>
            </thead>
            <tbody>
              {records.map((record) => (
                <AuditRow key={record.seq} record={record} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {log.hasNextPage && (
        <button
          type="button"
          className={`${buttonClass.secondary} self-start`}
          disabled={log.isFetchingNextPage}
          onClick={() => void log.fetchNextPage()}
        >
          {t('settings.loadMore')}
        </button>
      )}
    </section>
  )
}

function AuditRow({ record }: { record: AuditRecord }) {
  const t = useT()
  const language = useLanguage()
  const [open, setOpen] = useState(false)
  const Chevron = open ? ChevronDown : ChevronRight
  const denied = record.result === 'denied' || record.result === 'blocked' || record.result.endsWith('_failed')
  return (
    <Fragment>
      <tr data-seq={record.seq}>
        <td>
          <button
            type="button"
            className={`${iconButtonClass} size-6`}
            aria-expanded={open}
            aria-label={t('settings.showDetails', { seq: record.seq })}
            onClick={() => setOpen((value) => !value)}
          >
            <Chevron size={12} aria-hidden="true" />
          </button>
        </td>
        <td className="whitespace-nowrap">{formatTime(language, record.ts)}</td>
        <td className={denied ? 'text-critical' : undefined}>{record.result}</td>
        <td className="font-mono">{record.origin ?? ''}</td>
        <td className="font-mono">{record.origin_detail ?? ''}</td>
        <td className="font-mono">{record.op ?? ''}</td>
        <td className="font-mono">{record.path ?? ''}</td>
        <td className="font-mono">{record.rule ?? ''}</td>
        <td className="font-mono">{record.code ?? ''}</td>
        <td className="font-mono">{record.commit === null ? '' : record.commit.slice(0, 10)}</td>
      </tr>
      {open && (
        <tr>
          <td colSpan={10}>
            {record.details === null ? (
              <span className="text-muted">{t('settings.noDetails')}</span>
            ) : (
              <pre className="font-mono text-xs whitespace-pre-wrap">{JSON.stringify(record.details, null, 2)}</pre>
            )}
          </td>
        </tr>
      )}
    </Fragment>
  )
}
