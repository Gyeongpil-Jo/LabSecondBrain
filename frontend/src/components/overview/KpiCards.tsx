import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { listAuditReports, getAuditSummary } from '@/api/audit'
import { keys } from '@/api/keys'
import { getProfile } from '@/api/profiles'
import type { AuditSummary, JsonObject } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { toneClass } from '@/components/common/styles'
import { AuditActions } from '@/components/overview/AuditActions'
import { useStatus } from '@/components/shell/useShellData'
import { useT, type PlainMessageKey } from '@/i18n'
import type { TablesRouteState } from '@/lib/columns'
import { openNote } from '@/nav'

/** 06 6.3: the Overview lists the latest five reports; the cards open the newest one. */
export const REPORT_LIMIT = 5

/** The `analysis` block of a ProfileSnapshot (01 2.5), as far as the cards need it. */
export type AnalysisBlock = { entity: string; state_field: string; pending_value: string; quality_field: string | null }

/** 03 6.2: "quality to check" is `quality_field == check`. */
export const QUALITY_CHECK_VALUE = 'check'

function text(object: JsonObject, key: string): string | null {
  const value = object[key]
  return typeof value === 'string' && value !== '' ? value : null
}

/** Reads `profile.analysis` from GET /api/profiles/{id}; null when the profile declares no analysis. */
export function analysisOf(profile: JsonObject | null | undefined): AnalysisBlock | null {
  const analysis = profile?.analysis
  if (typeof analysis !== 'object' || analysis === null || Array.isArray(analysis)) return null
  const entity = text(analysis, 'entity')
  const stateField = text(analysis, 'state_field')
  const pendingValue = text(analysis, 'pending_value')
  if (entity === null || stateField === null || pendingValue === null) return null
  return {
    entity,
    state_field: stateField,
    pending_value: pendingValue,
    quality_field: text(analysis, 'quality_field'),
  }
}

type CardKey = keyof AuditSummary

const LARGE: readonly { key: CardKey; label: PlainMessageKey }[] = [
  { key: 'pending_analysis', label: 'overview.pendingAnalysis' },
  { key: 'quality_check', label: 'overview.qualityCheck' },
  { key: 'pending_candidates', label: 'overview.pendingCandidates' },
  { key: 'lineage_warnings', label: 'overview.lineageWarnings' },
]

const SMALL: readonly { key: CardKey; label: PlainMessageKey }[] = [
  { key: 'broken_links', label: 'overview.brokenLinks' },
  { key: 'data_path_issues', label: 'overview.dataPathIssues' },
  { key: 'orphans', label: 'overview.orphans' },
  { key: 'profile_issues', label: 'overview.profileIssues' },
]

/** KPI cards from GET /api/audit/summary; each card leads to where its items are (06 6.3). */
export function KpiCards() {
  const t = useT()
  const navigate = useNavigate()
  const [suggestAudit, setSuggestAudit] = useState(false)
  const summary = useQuery({ queryKey: keys.auditSummary(), queryFn: ({ signal }) => getAuditSummary(signal) })
  const reports = useQuery({
    queryKey: keys.auditReports(REPORT_LIMIT),
    queryFn: ({ signal }) => listAuditReports(REPORT_LIMIT, signal),
  })
  const profileId = useStatus().data?.active_profile ?? null
  const profile = useQuery({
    queryKey: keys.profile(profileId ?? ''),
    queryFn: ({ signal }) => getProfile(profileId ?? '', signal),
    enabled: profileId !== null,
  })
  const analysis = analysisOf(profile.data?.profile)

  const toTables = (field: string | null, value: string): void => {
    if (analysis === null || field === null) return
    const state: TablesRouteState = { filters: [{ field, value: { kind: 'enum', anyOf: [value] } }] }
    void navigate(`/tables?type=${encodeURIComponent(analysis.entity)}`, { state })
  }

  const openLatestReport = (): void => {
    const latest = reports.data?.items[0]
    if (latest === undefined) setSuggestAudit(true)
    else openNote(latest.path)
  }

  const onCard = (key: CardKey): void => {
    if (key === 'pending_analysis') toTables(analysis?.state_field ?? null, analysis?.pending_value ?? '')
    else if (key === 'quality_check') toTables(analysis?.quality_field ?? null, QUALITY_CHECK_VALUE)
    else if (key === 'pending_candidates') void navigate('/approvals?decision=pending')
    else openLatestReport()
  }

  const disabledReason = (key: CardKey): string | undefined => {
    if (key === 'pending_analysis' && analysis === null) return t('overview.noAnalysis')
    if (key === 'quality_check' && (analysis === null || analysis.quality_field === null))
      return t('overview.noAnalysis')
    return undefined
  }

  if (summary.isError) return <ErrorPanel error={summary.error} onRetry={() => void summary.refetch()} />
  const data = summary.data
  return (
    <section aria-label={t('overview.kpiLabel')} className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {LARGE.map((card) => (
          <Card
            key={card.key}
            label={t(card.label)}
            value={data?.[card.key]}
            size="large"
            disabledReason={disabledReason(card.key)}
            onClick={() => onCard(card.key)}
          />
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {SMALL.map((card) => (
          <Card
            key={card.key}
            label={t(card.label)}
            value={data?.[card.key]}
            size="small"
            onClick={() => onCard(card.key)}
          />
        ))}
      </div>
      {suggestAudit && (
        <div
          className={`flex flex-wrap items-center gap-3 rounded-md border px-3 py-2 text-sm ${toneClass.info}`}
          role="status"
        >
          <span className="flex-1">{t('overview.noReportYet')}</span>
          <AuditActions only="audit" />
        </div>
      )}
    </section>
  )
}

function Card({
  label,
  value,
  size,
  disabledReason,
  onClick,
}: {
  label: string
  value: number | undefined
  size: 'large' | 'small'
  disabledReason?: string
  onClick: () => void
}) {
  const large = size === 'large'
  return (
    <button
      type="button"
      className={`flex flex-col items-start gap-1 rounded-lg border border-border bg-surface text-left transition-colors hover:bg-surface-alt disabled:cursor-not-allowed disabled:opacity-60 ${
        large ? 'px-4 py-3' : 'px-3 py-2'
      }`}
      disabled={disabledReason !== undefined}
      title={disabledReason}
      onClick={onClick}
    >
      <span className={large ? 'text-sm text-muted' : 'text-xs text-muted'}>{label}</span>
      <span className={`font-semibold tabular-nums ${large ? 'text-3xl' : 'text-lg'}`}>
        {value === undefined ? '–' : value}
      </span>
    </button>
  )
}
