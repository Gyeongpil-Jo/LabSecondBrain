// The table of one note type (06 9.1-9.2, 9.4): rows fetched once with
// limit 5000 and filtered, sorted and grouped on screen; after a truncated
// result the filters that have an exact server operator are sent along.
// Analysis-entity rows get the "분석 실행" button.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useMemo, useState } from 'react'
import { keys } from '@/api/keys'
import { listPendingMeasurements, runMeasurements } from '@/api/measurements'
import { getProfile } from '@/api/profiles'
import { queryTable } from '@/api/tables'
import type { PendingMeasurement, TableQuery, TableRow } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useCapabilities, useStatus } from '@/components/shell/useShellData'
import { MAX_RUN_PATHS, blockedText, rowAnalysis } from '@/components/tables/analysis'
import { FilterBar } from '@/components/tables/FilterBar'
import { NoteTable } from '@/components/tables/NoteTable'
import { ResultDrawer } from '@/components/tables/ResultDrawer'
import { errorMessage, useLanguage, useT } from '@/i18n'
import {
  buildColumnSpecs,
  readAnalysisBlock,
  readEntityProfile,
  toServerFilters,
  type ColumnFilterEntry,
} from '@/lib/columns'
import { pushNotice } from '@/lib/store'

/** 06 9.1: one request with this limit; the rest happens on screen. */
export const TABLE_ROW_LIMIT = 5000
/** GET /api/measurements/pending page size (05 1.4 maximum). */
const PENDING_LIMIT = 500
const SERVER_FILTER_DELAY_MS = 400

export type EntityTableProps = {
  type: string
  /** `profile_id` of the type in GET /api/tables/types; null for undeclared types. */
  profileId: string | null
  /** Filters set on mount, e.g. from the Overview KPI cards' router state (06 6.3). */
  initialFilters?: readonly ColumnFilterEntry[]
}

export function EntityTable({ type, profileId, initialFilters }: EntityTableProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const activeProfile = useStatus().data?.active_profile ?? null
  const rawRoot = useCapabilities().data?.roots.raw.host_display ?? null

  const [filters, setFilters] = useState<ColumnFilterEntry[]>(() => [...(initialFilters ?? [])])
  const [hidden, setHidden] = useState<string[]>([])
  const [grouping, setGrouping] = useState<string[]>([])
  const [drawerRow, setDrawerRow] = useState<TableRow | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [confirmPaths, setConfirmPaths] = useState<string[] | null>(null)

  const baseQuery: TableQuery = { type, limit: TABLE_ROW_LIMIT }
  const base = useQuery({
    queryKey: keys.tableQuery(baseQuery),
    queryFn: ({ signal }) => queryTable(baseQuery, signal),
  })

  const debouncedFilters = useDebouncedValue(filters, SERVER_FILTER_DELAY_MS)
  const baseSpecs = base.data?.columns
  const serverFilters = useMemo(
    () =>
      base.data?.truncated && baseSpecs ? toServerFilters(debouncedFilters, buildColumnSpecs(baseSpecs, null)) : [],
    [base.data?.truncated, baseSpecs, debouncedFilters],
  )
  const filteredQuery: TableQuery | null =
    serverFilters.length > 0 ? { type, limit: TABLE_ROW_LIMIT, filters: serverFilters } : null
  const filtered = useQuery({
    queryKey: keys.tableQuery(filteredQuery ?? baseQuery),
    queryFn: ({ signal }) => queryTable(filteredQuery ?? baseQuery, signal),
    enabled: filteredQuery !== null,
    placeholderData: keepPreviousData,
  })
  const result = filteredQuery !== null ? (filtered.data ?? base.data) : base.data

  const typeProfile = useQuery({
    queryKey: keys.profile(profileId ?? ''),
    queryFn: ({ signal }) => getProfile(profileId ?? '', signal),
    enabled: profileId !== null,
  })
  const active = useQuery({
    queryKey: keys.profile(activeProfile ?? ''),
    queryFn: ({ signal }) => getProfile(activeProfile ?? '', signal),
    enabled: activeProfile !== null,
  })
  const entityProfile = useMemo(() => readEntityProfile(typeProfile.data?.profile, type), [typeProfile.data, type])
  const analysis = useMemo(() => readAnalysisBlock(active.data?.profile), [active.data])
  const isAnalysisEntity = analysis !== null && analysis.entity === type

  const pendingParams = { limit: PENDING_LIMIT }
  const pending = useQuery({
    queryKey: keys.measurementsPending(pendingParams),
    queryFn: ({ signal }) => listPendingMeasurements(pendingParams, signal),
    enabled: isAnalysisEntity,
  })
  const pendingByPath = useMemo(
    () => new Map<string, PendingMeasurement>((pending.data?.items ?? []).map((item) => [item.path, item])),
    [pending.data],
  )

  const specs = useMemo(() => buildColumnSpecs(result?.columns ?? [], entityProfile), [result?.columns, entityProfile])
  const visible = useMemo(() => specs.filter((spec) => !hidden.includes(spec.key)), [specs, hidden])
  const rows = result?.rows ?? []
  const nameOf = (path: string): string => rows.find((row) => row.path === path)?.name ?? path

  const run = useMutation({
    mutationFn: (paths: string[]) => runMeasurements(paths),
    onSuccess: ({ jobs, rejected }) => {
      for (const job of jobs) trackJob(client, job, language)
      for (const item of rejected)
        pushNotice(
          'warning',
          t('tables.runRejected', { name: nameOf(item.path), reason: blockedText(language, item.code) }),
        )
      setSelected([])
      setConfirmPaths(null)
      void client.invalidateQueries({ queryKey: keys.measurementsPending() })
    },
    onError: (error) => {
      setConfirmPaths(null)
      pushNotice('critical', errorMessage(language, error))
    },
  })

  const analysisOf = (row: TableRow) => (isAnalysisEntity ? rowAnalysis(row, analysis, pendingByPath) : null)

  /** rollback_hold rows ask first (06 9.4); the rest is sent at once. */
  const requestRun = (paths: string[]): void => {
    const batch = paths.slice(0, MAX_RUN_PATHS)
    const needsConfirm = batch.some((path) => {
      const row = rows.find((item) => item.path === path)
      const state = row === undefined ? null : analysisOf(row)
      return state?.state === 'pending' && state.confirm
    })
    if (needsConfirm) setConfirmPaths(batch)
    else run.mutate(batch)
  }

  const runAction = (row: TableRow) => {
    const state = analysisOf(row)
    if (state === null || state.state !== 'pending') return null
    const reason = gates.analysis ?? (state.runnable ? null : blockedText(language, state.blocked ?? ''))
    const hint = state.blocked !== null ? blockedText(language, state.blocked) : null
    return (
      <div className="flex flex-col items-start gap-0.5">
        <button
          type="button"
          className={`${buttonClass.secondary} py-1 text-xs`}
          disabled={reason !== null || run.isPending}
          title={reason ?? undefined}
          onClick={() => requestRun([row.path])}
        >
          <Play size={12} aria-hidden="true" />
          {t('tables.runAnalysis')}
        </button>
        {(reason ?? hint) !== null && <span className="text-xs text-muted">{reason ?? hint}</span>}
      </div>
    )
  }

  const selectCell = (row: TableRow) => {
    const state = analysisOf(row)
    if (state === null || state.state !== 'pending' || !state.runnable || gates.analysis !== null) return null
    const checked = selected.includes(row.path)
    const full = !checked && selected.length >= MAX_RUN_PATHS
    return (
      <input
        type="checkbox"
        aria-label={t('tables.selectRow', { name: row.name })}
        checked={checked}
        disabled={full}
        title={full ? t('tables.selectionLimit') : undefined}
        onChange={() =>
          setSelected((current) => (checked ? current.filter((path) => path !== row.path) : [...current, row.path]))
        }
      />
    )
  }

  if (base.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (base.isError) return <ErrorPanel error={base.error} onRetry={() => void base.refetch()} />
  if (rows.length === 0 && filteredQuery === null) return <EmptyState title={t('tables.noRows')} />

  return (
    <div className="flex min-h-0 flex-col gap-3">
      {base.data.truncated && (
        <p role="status" className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
          {t('tables.truncated')}
        </p>
      )}
      {filtered.isError && <ErrorPanel error={filtered.error} onRetry={() => void filtered.refetch()} />}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <FilterBar
          specs={specs}
          visible={visible.map((spec) => spec.key)}
          onVisibleChange={(keysShown) =>
            setHidden(specs.map((spec) => spec.key).filter((key) => !keysShown.includes(key)))
          }
          filters={filters}
          onFiltersChange={setFilters}
          grouping={grouping}
          onGroupingChange={setGrouping}
          rows={rows}
        />
        {isAnalysisEntity && selected.length > 0 && (
          <button
            type="button"
            className={buttonClass.primary}
            disabled={gates.analysis !== null || run.isPending}
            title={gates.analysis ?? undefined}
            onClick={() => requestRun(selected)}
          >
            <Play size={14} aria-hidden="true" />
            {t('tables.runSelected', { count: selected.length })}
          </button>
        )}
      </div>
      <NoteTable
        rows={rows}
        specs={visible}
        filters={filters}
        grouping={grouping}
        rawRoot={rawRoot}
        onOpenRow={setDrawerRow}
        renderSelect={isAnalysisEntity ? selectCell : undefined}
        renderAction={isAnalysisEntity ? runAction : undefined}
        actionHeader={t('tables.analysisColumn')}
      />
      <ResultDrawer
        row={drawerRow}
        onClose={() => setDrawerRow(null)}
        analysis={analysis}
        statusColors={entityProfile?.statusColors ?? null}
        analysisGate={gates.analysis}
      />
      <Dialog
        open={confirmPaths !== null}
        onClose={() => setConfirmPaths(null)}
        title={t('tables.confirmRollbackTitle')}
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setConfirmPaths(null)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className={buttonClass.primary}
              disabled={run.isPending}
              onClick={() => {
                if (confirmPaths !== null) run.mutate(confirmPaths)
              }}
            >
              {t('tables.confirmRun')}
            </button>
          </>
        }
      >
        <p className="text-sm">
          {t('tables.confirmRollbackBody', {
            names: (confirmPaths ?? [])
              .filter((path) => pendingByPath.get(path)?.blocked === 'rollback_hold')
              .map(nameOf)
              .join(', '),
          })}
        </p>
      </Dialog>
    </div>
  )
}
