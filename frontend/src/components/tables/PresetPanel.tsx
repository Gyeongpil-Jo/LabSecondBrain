// One preset tab (06 9.3): parameter inputs over the server-computed result.
// The screen only draws PresetResult; aggregation is the server's job.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Play } from 'lucide-react'
import { lazy, Suspense, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { runPreset } from '@/api/tables'
import type { Json, LineageGraph, ParamDef, PresetColumn, PresetInfo, PresetNoteCell, PresetResult } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteCombobox } from '@/components/common/NoteCombobox'
import { NoteLink } from '@/components/common/NoteLink'
import { buttonClass, inputClass } from '@/components/common/styles'
import { BAR_CHART_MAX_CATEGORIES, BarChart, barChartData } from '@/components/tables/BarChart'
import { StatusBadge, UncertainMark } from '@/components/tables/cells'
import { errorMessage, localize, useLanguage, useT } from '@/i18n'
import { cellText, columnKind, isUncertain, sortRows, type SortEntry, type SortSpec } from '@/lib/columns'
import { layoutLineage, lineageOf } from '@/lib/lineageLayout'
import { pushNotice } from '@/lib/store'

type ParamValues = Readonly<Record<string, string>>
type ParamPayload = Record<string, Json>

function defaultText(value: Json | null): string {
  if (value === null || typeof value === 'object') return ''
  return String(value)
}

export function initialParamValues(params: readonly ParamDef[]): Record<string, string> {
  return Object.fromEntries(params.map((param) => [param.name, defaultText(param.default)]))
}

export function requiredFilled(params: readonly ParamDef[], values: ParamValues): boolean {
  return params.every((param) => !param.required || (values[param.name] ?? '').trim() !== '')
}

/** Typed `params` for POST .../run; empty inputs are left out so the server applies its default. */
export function paramPayload(params: readonly ParamDef[], values: ParamValues): ParamPayload {
  const out: ParamPayload = {}
  for (const param of params) {
    const text = (values[param.name] ?? '').trim()
    if (text === '') continue
    if (param.type === 'number' || param.type === 'integer') {
      const value = Number(text)
      out[param.name] = Number.isFinite(value) ? value : text
    } else {
      out[param.name] = text
    }
  }
  return out
}

function isNoteCell(cell: Json | undefined): cell is PresetNoteCell & Json {
  return typeof cell === 'object' && cell !== null && !Array.isArray(cell) && typeof cell.name === 'string'
}

export type PresetPanelProps = { preset: PresetInfo }

export function PresetPanel({ preset }: PresetPanelProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const [values, setValues] = useState<Record<string, string>>(() => initialParamValues(preset.params))
  // Run at once when every required parameter has a value (06 9.3).
  const [submitted, setSubmitted] = useState<ParamPayload | null>(() =>
    requiredFilled(preset.params, values) ? paramPayload(preset.params, values) : null,
  )

  const query = useQuery({
    queryKey: keys.presetRun(preset.id, submitted ?? {}),
    queryFn: ({ signal }) => runPreset(preset.id, submitted ?? {}, signal),
    enabled: submitted !== null,
  })

  const errorCode = isApiError(query.error) ? query.error.code : null
  const invalidParam =
    errorCode === 'param_invalid' && isApiError(query.error) && typeof query.error.details?.param === 'string'
      ? query.error.details.param
      : null

  useEffect(() => {
    if (errorCode !== 'preset_not_found') return
    pushNotice('warning', t('tables.presetNotFound'))
    void client.invalidateQueries({ queryKey: keys.presets() })
  }, [errorCode, client, t])

  const submit = (event: FormEvent): void => {
    event.preventDefault()
    const payload = paramPayload(preset.params, values)
    if (submitted !== null && JSON.stringify(payload) === JSON.stringify(submitted)) void query.refetch()
    else setSubmitted(payload)
  }

  return (
    <div className="flex flex-col gap-4">
      {preset.description !== null && <p className="text-sm text-muted">{localize(preset.description, language)}</p>}
      {preset.params.length > 0 && (
        <form
          onSubmit={submit}
          aria-label={t('tables.presetParams')}
          className="flex flex-wrap items-end gap-3 rounded-md border border-border p-3"
        >
          {preset.params.map((param) => (
            <ParamInput
              key={param.name}
              param={param}
              value={values[param.name] ?? ''}
              error={invalidParam === param.name && query.error ? errorMessage(language, query.error) : null}
              onChange={(value) => setValues((current) => ({ ...current, [param.name]: value }))}
            />
          ))}
          <button type="submit" className={buttonClass.primary} disabled={!requiredFilled(preset.params, values)}>
            <Play size={14} aria-hidden="true" />
            {t('tables.runPreset')}
          </button>
        </form>
      )}
      {preset.params.length === 0 && submitted === null && (
        <button type="button" className={`${buttonClass.primary} self-start`} onClick={() => setSubmitted({})}>
          {t('tables.runPreset')}
        </button>
      )}

      {submitted === null ? (
        <p className="text-sm text-muted">{t('tables.presetFillRequired')}</p>
      ) : query.isPending ? (
        <p className="text-sm text-muted">{t('common.loading')}</p>
      ) : query.isError ? (
        invalidParam !== null ? null : (
          <div className="flex flex-col items-start gap-2">
            <ErrorPanel error={query.error} className="w-full" />
            {errorCode !== 'preset_not_found' && (
              <button type="button" className={buttonClass.secondary} onClick={() => void query.refetch()}>
                {t('tables.rerun')}
              </button>
            )}
          </div>
        )
      ) : (
        <PresetResultView result={query.data} />
      )}
    </div>
  )
}

function ParamInput({
  param,
  value,
  error,
  onChange,
}: {
  param: ParamDef
  value: string
  error: string | null
  onChange: (value: string) => void
}) {
  const t = useT()
  const language = useLanguage()
  const label = localize(param.label, language) || param.name
  const id = `preset-param-${param.name}`
  const describedBy = error === null ? undefined : `${id}-error`
  const common = {
    id,
    'aria-invalid': error !== null || undefined,
    'aria-describedby': describedBy,
    className: `${inputClass} w-44`,
  }

  let input
  switch (param.type) {
    case 'number':
    case 'integer':
      input = (
        <input
          {...common}
          type="number"
          min={param.min ?? undefined}
          max={param.max ?? undefined}
          step={param.type === 'integer' ? 1 : 'any'}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      )
      break
    case 'enum':
      input = (
        <select {...common} value={value} onChange={(event) => onChange(event.target.value)}>
          {!param.required && <option value="">{t('tables.enumAny')}</option>}
          {param.required && value === '' && <option value="" />}
          {(param.values ?? []).map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      )
      break
    case 'date':
      input = <input {...common} type="date" value={value} onChange={(event) => onChange(event.target.value)} />
      break
    case 'note':
      input = (
        <NoteCombobox
          id={id}
          label={label}
          value={value}
          onChange={onChange}
          types={param.note_types ?? undefined}
          className="w-56"
        />
      )
      break
    case 'text':
      input = <input {...common} value={value} onChange={(event) => onChange(event.target.value)} />
      break
  }

  return (
    <div className="flex flex-col gap-1 text-sm">
      <label htmlFor={id} className="font-medium">
        {label}
        {param.required && <span className="ml-1 text-xs font-normal text-muted">({t('tables.required')})</span>}
      </label>
      {input}
      {error !== null && (
        <span id={describedBy} role="alert" className="text-xs text-critical">
          {error}
        </span>
      )}
    </div>
  )
}

function PresetResultView({ result }: { result: PresetResult }) {
  const t = useT()
  if (result.kind === 'lineage') return <LineageResult root={result.root} graph={result.graph} />
  const view = result.view
  const bar = view !== null && view.type === 'bar' ? view : null
  const data = bar === null ? [] : barChartData(result.columns, result.rows, bar.x, bar.y)
  const labelOf = (key: string): string => result.columns.find((column) => column.key === key)?.label ?? key

  return (
    <div className="flex flex-col gap-3">
      {result.truncated && (
        <p role="status" className="text-sm text-warning">
          {t('tables.presetTruncated', { total: result.rows.length })}
        </p>
      )}
      {bar !== null &&
        (data.length > BAR_CHART_MAX_CATEGORIES ? (
          <p className="text-sm text-muted">{t('tables.chartTooMany')}</p>
        ) : (
          <BarChart data={data} label={t('tables.chartLabel', { x: labelOf(bar.x), y: labelOf(bar.y) })} />
        ))}
      {result.rows.length === 0 ? (
        <p className="text-sm text-muted">{t('tables.presetEmpty')}</p>
      ) : (
        <PresetTable columns={result.columns} rows={result.rows} />
      )}
    </div>
  )
}

/** Read-only table with header sorting only (the result is already aggregated). */
export function PresetTable({ columns, rows }: { columns: readonly PresetColumn[]; rows: readonly Json[][] }) {
  const t = useT()
  const [sorting, setSorting] = useState<SortEntry[]>([])
  const indexOf = useMemo(() => new Map(columns.map((column, index) => [column.key, index])), [columns])
  const specs = useMemo(
    () =>
      new Map<string, SortSpec>(
        columns.map((column) => [column.key, { kind: column.note ? 'text' : columnKind(column), enumOrder: null }]),
      ),
    [columns],
  )
  const sorted = useMemo(
    () =>
      sortRows(
        rows,
        sorting,
        (row, id) => {
          const cell = row[indexOf.get(id) ?? -1]
          return isNoteCell(cell) ? cell.name : cell
        },
        (id) => specs.get(id) ?? { kind: 'text', enumOrder: null },
      ),
    [rows, sorting, indexOf, specs],
  )

  // Header click: ascending, descending, off; Shift adds the column to a multi sort (06 9.2).
  const toggle = (key: string, multi: boolean): void =>
    setSorting((current) => {
      const existing = current.find((entry) => entry.id === key)
      const next: SortEntry | null =
        existing === undefined ? { id: key, desc: false } : existing.desc ? null : { id: key, desc: true }
      const others = multi ? current.filter((entry) => entry.id !== key) : []
      if (next === null) return others
      return multi && existing !== undefined
        ? current.map((entry) => (entry.id === key ? next : entry))
        : [...others, next]
    })

  return (
    <div className="overflow-auto rounded-md border border-border">
      <table className="note-table w-full border-collapse text-sm">
        <thead>
          <tr>
            {columns.map((column) => {
              const entry = sorting.find((item) => item.id === column.key)
              const numeric = !column.note && columnKind(column) === 'number'
              return (
                <th
                  key={column.key}
                  scope="col"
                  aria-sort={entry === undefined ? undefined : entry.desc ? 'descending' : 'ascending'}
                  className={`border-b border-border px-2 py-1.5 font-medium whitespace-nowrap ${numeric ? 'text-right' : 'text-left'}`}
                >
                  <button
                    type="button"
                    className="inline-flex items-center gap-1 hover:text-accent"
                    onClick={(event) => toggle(column.key, event.shiftKey)}
                  >
                    {column.label}
                    {entry !== undefined &&
                      (entry.desc ? (
                        <ArrowDown size={12} aria-label={t('tables.sortDescending')} />
                      ) : (
                        <ArrowUp size={12} aria-label={t('tables.sortAscending')} />
                      ))}
                  </button>
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-b border-border last:border-b-0">
              {columns.map((column, index) => (
                <td
                  key={column.key}
                  className={`px-2 py-1 align-top ${!column.note && columnKind(column) === 'number' ? 'text-right tabular-nums' : ''}`}
                >
                  <PresetCell column={column} cell={row[index]} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function PresetCell({ column, cell }: { column: PresetColumn; cell: Json | undefined }) {
  if (column.note && isNoteCell(cell)) return <NoteLink name={cell.name} path={cell.path} />
  if (isUncertain(cell)) return <UncertainMark />
  return <>{cellText(cell, 'text')}</>
}

// 06 2.1: React Flow stays out of the Tables chunk.
const LineageCanvas = lazy(() =>
  import('@/components/lineage/LineageCanvas').then((module) => ({ default: module.LineageCanvas })),
)

function ignoreSelect(): void {}

/** 06 9.3: the lineage preset's graph, with the root's lineage highlighted; nothing here writes. */
function LineagePreview({ root, graph }: { root: string; graph: LineageGraph }) {
  const positions = useMemo(
    () =>
      layoutLineage(
        graph.nodes.map((node) => ({ id: node.path, column: node.column, name: node.name })),
        graph.edges,
      ),
    [graph.nodes, graph.edges],
  )
  const highlight = useMemo(() => lineageOf(root, graph.edges), [root, graph.edges])
  return (
    <div className="h-[420px] overflow-hidden rounded-md border border-border">
      <Suspense fallback={<div className="h-full w-full animate-pulse bg-surface-alt" />}>
        <LineageCanvas
          graph={graph}
          positions={positions}
          selected={root}
          highlight={highlight}
          onSelect={ignoreSelect}
        />
      </Suspense>
    </div>
  )
}

function LineageResult({ root, graph }: { root: string; graph: LineageGraph }) {
  const t = useT()
  const language = useLanguage()
  const typeLabel = (type: string): string =>
    localize(graph.columns.find((column) => column.type === type)?.label, language) || type
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <h3 className="text-sm font-semibold">{t('tables.lineageNodes')}</h3>
        <Link to={`/lineage?root=${encodeURIComponent(root)}`} className={buttonClass.secondary}>
          {t('tables.openInLineage')}
        </Link>
      </div>
      {graph.nodes.length > 0 && <LineagePreview root={root} graph={graph} />}
      <div className="overflow-auto rounded-md border border-border">
        <table className="note-table w-full border-collapse text-sm">
          <thead>
            <tr className="text-left">
              <th scope="col" className="border-b border-border px-2 py-1.5 font-medium">
                {t('tables.nodeName')}
              </th>
              <th scope="col" className="border-b border-border px-2 py-1.5 font-medium">
                {t('tables.nodeType')}
              </th>
              <th scope="col" className="border-b border-border px-2 py-1.5 font-medium">
                {t('tables.nodeStatus')}
              </th>
            </tr>
          </thead>
          <tbody>
            {graph.nodes.map((node) => (
              <tr
                key={node.path}
                className={`border-b border-border last:border-b-0 ${node.path === root ? 'font-semibold' : ''}`}
              >
                <td className="px-2 py-1">
                  <NoteLink name={node.name} path={node.path} />
                </td>
                <td className="px-2 py-1">{typeLabel(node.type)}</td>
                <td className="px-2 py-1">
                  {node.status !== null && <StatusBadge value={node.status} color={node.color} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
