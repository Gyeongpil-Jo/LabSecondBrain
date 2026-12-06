// The right-hand detail of the Lineage view (06 8.1).

import { useQuery } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { getLineageSummary } from '@/api/notes'
import type { LineageGraph, LineageNode } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { StatusBadge } from '@/components/common/StatusBadge'
import { codeMessage, localize, useLanguage, useT } from '@/i18n'
import { openNote } from '@/nav'

export type LineageDetailProps = {
  graph: LineageGraph
  node: LineageNode | null
  onFocusRoot: (path: string) => void
}

function basename(path: string): string {
  const name = path.slice(path.lastIndexOf('/') + 1)
  return name.replace(/\.md$/i, '')
}

function NodeWarnings({ path }: { path: string }) {
  const t = useT()
  const language = useLanguage()
  const summary = useQuery({
    queryKey: keys.lineageSummary(path),
    queryFn: ({ signal }) => getLineageSummary(path, signal),
  })
  if (summary.isPending) return <div className="h-10 animate-pulse rounded bg-surface-alt" />
  if (summary.isError) return <ErrorPanel error={summary.error} onRetry={() => void summary.refetch()} />
  const warnings = summary.data.warnings
  if (warnings.length === 0) return <p className="text-sm text-muted">{t('lineage.warningsNone')}</p>
  return (
    <ul className="flex flex-col gap-1 text-sm" aria-label={t('lineage.warningsTitle')}>
      {warnings.map((warning, index) => {
        const message = codeMessage(language, 'lineage', warning.code)
        return (
          <li key={`${warning.code}-${warning.field ?? ''}-${index}`} className="text-fg">
            {warning.field === null ? message : t('lineage.warningWithField', { message, field: warning.field })}
          </li>
        )
      })}
    </ul>
  )
}

export function LineageDetail({ graph, node, onFocusRoot }: LineageDetailProps) {
  const t = useT()
  const language = useLanguage()
  const typeLabel = (type: string): string =>
    localize(graph.columns.find((column) => column.type === type)?.label, language) || type

  return (
    <aside
      aria-label={t('lineage.detailLabel')}
      className="flex w-80 shrink-0 flex-col gap-4 overflow-y-auto border-l border-border p-4"
    >
      {node === null ? (
        <p className="text-sm text-muted">{t('lineage.detailEmpty')}</p>
      ) : (
        <section className="flex flex-col gap-2">
          <h2 className="text-base font-semibold break-words text-fg">{node.title || node.name}</h2>
          <p className="font-mono text-xs break-all text-muted">{node.name}</p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
            <dt className="text-muted">{t('lineage.detailType')}</dt>
            <dd className="text-fg">{typeLabel(node.type)}</dd>
            <dt className="text-muted">{t('lineage.detailStatus')}</dt>
            <dd>
              <StatusBadge status={node.status} color={node.color} emptyLabel={t('lineage.statusNone')} />
            </dd>
          </dl>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass.secondary} onClick={() => openNote(node.path)}>
              {t('lineage.openInWorkspace')}
            </button>
            <button type="button" className={buttonClass.ghost} onClick={() => onFocusRoot(node.path)}>
              {t('lineage.focusLineage')}
            </button>
          </div>
          <h3 className="mt-2 text-sm font-semibold text-fg">{t('lineage.warningsTitle')}</h3>
          <NodeWarnings path={node.path} />
        </section>
      )}
      <section className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold text-fg">{t('lineage.missingTitle')}</h3>
        {graph.missing.length === 0 ? (
          <p className="text-sm text-muted">{t('lineage.missingNone')}</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm" aria-label={t('lineage.missingTitle')}>
            {graph.missing.map((item) => (
              <li key={`${item.from_path}\n${item.field}\n${item.target_name}`} className="break-words text-fg">
                {t('lineage.missingItem', {
                  from: basename(item.from_path),
                  field: item.field,
                  target: item.target_name,
                })}
              </li>
            ))}
          </ul>
        )}
      </section>
    </aside>
  )
}
