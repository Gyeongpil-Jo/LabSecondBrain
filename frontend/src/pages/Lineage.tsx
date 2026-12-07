// The Lineage screen (06 6.6, 8): the lineage graph of the active profile or one `.canvas` board.
// URL: /lineage?root=<note path> or /lineage?canvas=<.canvas path> (06 2.1).

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { useSearchParams } from 'react-router'
import { listCanvases } from '@/api/canvas'
import { keys } from '@/api/keys'
import { getLineageGraph } from '@/api/lineage'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { inputClass } from '@/components/common/styles'
import { EMPTY_FILTER_INPUTS, filterKey, toLineageFilter, type FilterInputs } from '@/components/lineage/filter'
import { LineageFilterBar } from '@/components/lineage/LineageFilterBar'
import { LineageView } from '@/components/lineage/LineageView'
import { PROFILE_SETTINGS_URL } from '@/components/shell/StatusBanner'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'

/** Typing in the name and status inputs waits this long before a new graph request. */
export const FILTER_DELAY_MS = 300

/** React Flow stays out of the page chunk (06 2.1). */
const CanvasBoard = lazy(() =>
  import('@/components/lineage/CanvasBoard').then((module) => ({ default: module.CanvasBoard })),
)

function Skeleton() {
  return <div className="h-full w-full animate-pulse bg-surface-alt" data-testid="lineage-loading" />
}

function ViewSelect({ canvas, onChange }: { canvas: string | null; onChange: (canvas: string | null) => void }) {
  const t = useT()
  const list = useQuery({ queryKey: keys.canvasList(), queryFn: ({ signal }) => listCanvases(signal) })
  const items = list.data?.items ?? []
  const known = canvas === null || items.some((item) => item.path === canvas)
  return (
    <label className="flex flex-col gap-1 text-xs text-muted">
      {t('lineage.viewLabel')}
      <select
        className={`${inputClass} w-56`}
        value={canvas ?? ''}
        title={list.isError ? t('lineage.canvasListError') : undefined}
        onChange={(event) => onChange(event.target.value === '' ? null : event.target.value)}
      >
        <option value="">{t('lineage.viewLineage')}</option>
        <optgroup label={t('lineage.viewCanvases')}>
          {!known && canvas !== null && <option value={canvas}>{canvas}</option>}
          {items.map((item) => (
            <option key={item.path} value={item.path}>
              {item.path}
            </option>
          ))}
        </optgroup>
      </select>
    </label>
  )
}

export function Component() {
  const t = useT()
  const gates = useFeatureGates()
  const [params, setParams] = useSearchParams()
  const canvas = params.get('canvas')
  const root = params.get('root')
  const [inputs, setInputs] = useState<FilterInputs>(EMPTY_FILTER_INPUTS)
  const q = useDebouncedValue(inputs.q, FILTER_DELAY_MS)
  const statuses = useDebouncedValue(inputs.statuses, FILTER_DELAY_MS)
  const filter = toLineageFilter({ ...inputs, q, statuses }, root)
  const lineageOn = canvas === null && gates.lineage === null

  const graph = useQuery({
    queryKey: keys.lineageGraph(filter),
    queryFn: ({ signal }) => getLineageGraph(filter, signal),
    enabled: lineageOn,
    placeholderData: keepPreviousData,
  })

  const setParam = (name: 'canvas' | 'root', value: string | null): void => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (value === null) next.delete(name)
        else next.set(name, value)
        if (name === 'canvas' && value !== null) next.delete('root')
        return next
      },
      { replace: name === 'root' },
    )
  }

  let body
  if (canvas !== null) {
    body = (
      <Suspense fallback={<Skeleton />}>
        <CanvasBoard key={canvas} path={canvas} />
      </Suspense>
    )
  } else if (gates.lineage !== null) {
    // No active profile: lineage is off, opening canvases still works (06 6.5/6.6).
    body = (
      <EmptyState
        title={gates.lineage}
        action={{ label: t('lineage.openProfiles'), to: PROFILE_SETTINGS_URL }}
        className="mt-10"
      />
    )
  } else if (graph.isPending) {
    body = <Skeleton />
  } else if (graph.isError) {
    body = <ErrorPanel error={graph.error} onRetry={() => void graph.refetch()} className="m-4" />
  } else {
    body = (
      <LineageView
        key={filterKey(filter)}
        graph={graph.data}
        version={graph.dataUpdatedAt}
        filter={filter}
        updating={graph.isPlaceholderData}
        onFocusRoot={(path) => setParam('root', path)}
      />
    )
  }

  return (
    <section className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-end gap-x-4 gap-y-2 border-b border-border px-4 py-2">
        <h1 className="self-center text-lg font-semibold text-fg">{t('lineage.title')}</h1>
        <ViewSelect canvas={canvas} onChange={(value) => setParam('canvas', value)} />
        {lineageOn && (
          <LineageFilterBar
            inputs={inputs}
            onChange={setInputs}
            columns={graph.data?.columns ?? []}
            root={root}
            onRootChange={(value) => setParam('root', value)}
          />
        )}
      </header>
      <div className="min-h-0 flex-1">{body}</div>
    </section>
  )
}
