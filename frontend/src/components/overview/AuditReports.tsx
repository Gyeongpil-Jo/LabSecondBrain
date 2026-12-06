import { useQuery } from '@tanstack/react-query'
import { FileText } from 'lucide-react'
import { listAuditReports } from '@/api/audit'
import { keys } from '@/api/keys'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { REPORT_LIMIT } from '@/components/overview/KpiCards'
import { useT } from '@/i18n'
import { openNote } from '@/nav'

/** GET /api/audit/reports?limit=5; a report opens in the Workspace (06 6.3). */
export function AuditReports() {
  const t = useT()
  const reports = useQuery({
    queryKey: keys.auditReports(REPORT_LIMIT),
    queryFn: ({ signal }) => listAuditReports(REPORT_LIMIT, signal),
  })
  if (reports.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (reports.isError) return <ErrorPanel error={reports.error} onRetry={() => void reports.refetch()} />
  if (reports.data.items.length === 0) return <EmptyState title={t('overview.reportsEmpty')} />
  return (
    <ul className="flex flex-col gap-1">
      {reports.data.items.map((report) => (
        <li key={report.path}>
          <button
            type="button"
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-alt"
            onClick={() => openNote(report.path)}
          >
            <FileText size={14} className="shrink-0 text-muted" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">{report.name}</span>
            <span className="shrink-0 text-xs text-muted">{report.date ?? '—'}</span>
            <span className="shrink-0 font-mono text-xs text-muted">{report.profile ?? '—'}</span>
          </button>
        </li>
      ))}
    </ul>
  )
}
