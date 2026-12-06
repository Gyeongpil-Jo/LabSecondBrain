// Right side of the Workspace (06 6.2): backlinks, outlinks, related slides and
// the lineage summary of the open note.

import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { keys } from '@/api/keys'
import { getLineageSummary, getNoteLinks } from '@/api/notes'
import type { LineageSummary, Outlink } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { linkClass } from '@/components/common/styles'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { RelatedSlides } from '@/components/workspace/RelatedSlides'
import { groupBacklinks } from '@/components/workspace/workspaceModel'
import { codeMessage, useLanguage, useT } from '@/i18n'

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2 border-b border-border px-3 py-3" aria-label={title}>
      <h3 className="text-xs font-semibold tracking-wide text-muted uppercase">{title}</h3>
      {children}
    </section>
  )
}

export function LinkPanel({ path }: { path: string }) {
  const t = useT()
  return (
    <div className="flex flex-col">
      <NoteLinksSections path={path} />
      <Section title={t('workspace.relatedSlides')}>
        <RelatedSlides path={path} />
      </Section>
      <Section title={t('workspace.lineage')}>
        <LineageSummaryView path={path} />
      </Section>
    </div>
  )
}

function OutlinkItem({ link, from }: { link: Outlink; from: string }) {
  const t = useT()
  const label = link.display ?? link.name
  return (
    <li className="flex flex-wrap items-baseline gap-1.5 text-sm">
      <NoteLink name={link.name} path={link.path} from={from}>
        {label}
      </NoteLink>
      {link.path === null && (
        <span className="rounded border border-warning/40 bg-warning/10 px-1 text-xs">
          {link.ambiguous ? t('workspace.ambiguous') : t('workspace.broken')}
        </span>
      )}
      {link.kind === 'property' && link.field !== null && <span className="text-xs text-muted">{link.field}</span>}
      {link.kind === 'embed' && <span className="text-xs text-muted">{t('workspace.kindEmbed')}</span>}
    </li>
  )
}

function NoteLinksSections({ path }: { path: string }) {
  const t = useT()
  const links = useQuery({ queryKey: keys.links(path), queryFn: ({ signal }) => getNoteLinks(path, signal) })
  if (links.isPending) {
    return (
      <Section title={t('workspace.backlinks')}>
        <p className="text-sm text-muted">{t('common.loading')}</p>
      </Section>
    )
  }
  if (links.isError) {
    return (
      <Section title={t('workspace.backlinks')}>
        <ErrorPanel error={links.error} onRetry={() => void links.refetch()} />
      </Section>
    )
  }
  const { backlinks, outlinks, truncated } = links.data
  const groups = groupBacklinks(backlinks)
  return (
    <>
      <Section title={t('workspace.backlinksCount', { count: backlinks.length })}>
        {groups.length === 0 && <p className="text-sm text-muted">{t('workspace.noBacklinks')}</p>}
        {groups.map((group) => (
          <div key={`${group.kind}:${group.field ?? ''}`} className="flex flex-col gap-1">
            <h4 className="text-xs text-muted">
              {group.kind === 'property'
                ? t('workspace.kindProperty', { field: group.field ?? '' })
                : group.kind === 'embed'
                  ? t('workspace.kindEmbed')
                  : t('workspace.kindBody')}
            </h4>
            <ul className="flex flex-col gap-0.5">
              {group.items.map((link) => (
                <li key={`${link.path}:${link.line ?? ''}`} className="text-sm">
                  <NoteLink name={link.name} path={link.path}>
                    {link.title || link.name}
                  </NoteLink>
                </li>
              ))}
            </ul>
          </div>
        ))}
        {truncated && <p className="text-xs text-warning">{t('workspace.linksTruncated')}</p>}
      </Section>
      <Section title={t('workspace.outlinksCount', { count: outlinks.length })}>
        {outlinks.length === 0 && <p className="text-sm text-muted">{t('workspace.noOutlinks')}</p>}
        <ul className="flex flex-col gap-0.5">
          {outlinks.map((link, index) => (
            <OutlinkItem key={`${index}:${link.name}`} link={link} from={path} />
          ))}
        </ul>
        {truncated && <p className="text-xs text-warning">{t('workspace.linksTruncated')}</p>}
      </Section>
    </>
  )
}

function StatusBadge({ status }: { status: string | null }) {
  if (status === null || status === '') return null
  return <span className="rounded border border-border bg-surface-alt px-1 text-xs text-muted">{status}</span>
}

export function LineageSummaryView({ path }: { path: string }) {
  const t = useT()
  const language = useLanguage()
  const gates = useFeatureGates()
  const summary = useQuery({
    queryKey: keys.lineageSummary(path),
    queryFn: ({ signal }) => getLineageSummary(path, signal),
  })
  if (summary.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (summary.isError) return <ErrorPanel error={summary.error} onRetry={() => void summary.refetch()} />
  const data: LineageSummary = summary.data
  const empty = data.parents.length === 0 && data.children.length === 0 && data.warnings.length === 0
  return (
    <div className="flex flex-col gap-2 text-sm">
      {!data.in_active_profile && data.type !== null && (
        <p className="text-xs text-muted">{t('workspace.otherProfile', { profile: data.profile_id ?? '—' })}</p>
      )}
      {empty && <p className="text-muted">{t('workspace.noLineage')}</p>}
      {data.parents.length > 0 && (
        <div className="flex flex-col gap-1">
          <h4 className="text-xs text-muted">{t('workspace.parents')}</h4>
          <ul className="flex flex-col gap-1">
            {data.parents.map((parent) => (
              <li key={parent.field} className="flex flex-col gap-0.5">
                <span className="text-xs text-muted">
                  {parent.field} · {parent.parent_type}
                  {parent.required ? ` · ${t('workspace.required')}` : ''}
                </span>
                {parent.items.length === 0 && <span className="text-xs text-muted">—</span>}
                {parent.items.map((item, index) => (
                  <span key={`${index}:${item.name}`} className="flex flex-wrap items-center gap-1.5">
                    <NoteLink name={item.name} path={item.path} />
                    <StatusBadge status={item.status} />
                  </span>
                ))}
              </li>
            ))}
          </ul>
        </div>
      )}
      {data.children.length > 0 && (
        <div className="flex flex-col gap-1">
          <h4 className="text-xs text-muted">{t('workspace.children')}</h4>
          <ul className="flex flex-col gap-1.5">
            {data.children.map((group) => (
              <li key={`${group.type}:${group.field}`} className="flex flex-col gap-0.5">
                <span className="text-xs text-muted">
                  {t('workspace.childrenTotal', { type: group.type, field: group.field, total: group.total })}
                </span>
                {group.items.map((item) => (
                  <span key={item.path} className="flex flex-wrap items-center gap-1.5">
                    <NoteLink name={item.name} path={item.path} />
                    <StatusBadge status={item.status} />
                  </span>
                ))}
                {group.total > group.items.length && (
                  <span className="text-xs text-muted">
                    {t('workspace.childrenMore', { count: group.total - group.items.length })}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {data.warnings.length > 0 && (
        <ul className="flex flex-col gap-0.5">
          {data.warnings.map((warning, index) => (
            <li key={`${index}:${warning.code}`} className="text-xs text-warning">
              {codeMessage(language, 'lineage', warning.code)}
              {warning.field !== null && <span className="ml-1 font-mono text-muted">({warning.field})</span>}
            </li>
          ))}
        </ul>
      )}
      {gates.lineage === null ? (
        <Link to={`/lineage?root=${encodeURIComponent(path)}`} className={`${linkClass} text-xs`}>
          {t('workspace.viewInLineage')}
        </Link>
      ) : (
        <span className="text-xs text-muted" title={gates.lineage}>
          {t('workspace.viewInLineage')}
        </span>
      )}
    </div>
  )
}
