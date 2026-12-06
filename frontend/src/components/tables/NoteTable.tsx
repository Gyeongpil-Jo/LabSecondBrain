// The entity table of 06 9.1-9.2 on TanStack Table v9: typed filters, multi
// sort with blank values last, grouping with counts and means, 100 rows at a
// time. Filters and grouping are owned by the caller (FilterBar), sorting and
// expansion by the table.

import {
  aggregationFn_count,
  aggregationFn_mean,
  columnFilteringFeature,
  columnGroupingFeature,
  constructFilterFn,
  createColumnHelper,
  createExpandedRowModel,
  createFilteredRowModel,
  createGroupedRowModel,
  createSortedRowModel,
  metaHelper,
  rowAggregationFeature,
  rowExpandingFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type ColumnFiltersState,
  type ExpandedState,
  type SortingState,
} from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight } from 'lucide-react'
import { useMemo, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react'
import type { Json, TableRow } from '@/api/types'
import { NoteLink } from '@/components/common/NoteLink'
import { buttonClass } from '@/components/common/styles'
import { CellValue } from '@/components/tables/cells'
import { localize, useLanguage, useT } from '@/i18n'
import {
  cellKey,
  compareValues,
  isEmptyFilter,
  isGroupable,
  matchesFilter,
  type ColumnFilterEntry,
  type ColumnSpec,
  type FilterValue,
} from '@/lib/columns'

/** 06 9.2: no virtual scrolling, so rows are drawn 100 at a time (검토 필요). */
export const PAGE_ROWS = 100
const NAME_COLUMN = '__name'

type ColumnMeta = { spec: ColumnSpec | null }

/** One filter function for every column; the filter value is the tagged FilterValue. */
const typedFilter = constructFilterFn({
  filter: (_dataValue: unknown, filterValue: FilterValue, row: { original: TableRow }, columnId: string) =>
    matchesFilter(row.original.values[columnId], filterValue),
  autoRemove: (filterValue: FilterValue | undefined) => isEmptyFilter(filterValue),
})

/** Module scope: the feature registry must be referentially stable (06 9.1). */
const features = tableFeatures({
  columnMeta: metaHelper<ColumnMeta>(),
  columnFilteringFeature,
  filteredRowModel: createFilteredRowModel(),
  filterFns: { typed: typedFilter },
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  columnGroupingFeature,
  groupedRowModel: createGroupedRowModel(),
  rowAggregationFeature,
  aggregationFns: { count: aggregationFn_count, mean: aggregationFn_mean },
  rowExpandingFeature,
  expandedRowModel: createExpandedRowModel(),
})

const helper = createColumnHelper<typeof features, TableRow>()

function isInteractive(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest('a, button, input, select, label, textarea') !== null
}

function formatMean(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return ''
  return Number.isInteger(value) ? String(value) : value.toPrecision(4)
}

export type NoteTableProps = {
  rows: readonly TableRow[]
  /** Visible columns in order (the column picker rebuilds this array). */
  specs: readonly ColumnSpec[]
  filters: readonly ColumnFilterEntry[]
  grouping: readonly string[]
  /** Clicking a row outside its links and controls (06 9.2). */
  onOpenRow?: (row: TableRow) => void
  /** Host display root of the raw data folder, for `path` tooltips. */
  rawRoot?: string | null
  /** Leading cell, e.g. a selection checkbox. */
  renderSelect?: (row: TableRow) => ReactNode
  /** Trailing cell, e.g. the analysis button; `actionHeader` labels its column. */
  renderAction?: (row: TableRow) => ReactNode
  actionHeader?: string
}

export function NoteTable({
  rows,
  specs,
  filters,
  grouping,
  onOpenRow,
  rawRoot,
  renderSelect,
  renderAction,
  actionHeader,
}: NoteTableProps) {
  const t = useT()
  const language = useLanguage()
  const [sorting, setSorting] = useState<SortingState>([])
  const [expanded, setExpanded] = useState<ExpandedState>(true)
  const [limit, setLimit] = useState(PAGE_ROWS)

  const data = useMemo(() => [...rows], [rows])
  const columnFilters = useMemo<ColumnFiltersState>(
    () => filters.filter((filter) => !isEmptyFilter(filter.value)).map(({ id, value }) => ({ id, value })),
    [filters],
  )
  const groupingState = useMemo(() => [...grouping], [grouping])

  const columns = useMemo(() => {
    const dynamic = specs.map((spec) =>
      // accessorFn + explicit id: keys may contain dots or spaces (06 9.1).
      helper.accessor((row) => cellKey(row.values[spec.key], spec.kind), {
        id: spec.key,
        header: () => (
          <>
            {localize(spec.label, language) || spec.key}
            {spec.unit !== null && <span className="font-normal text-muted"> ({spec.unit})</span>}
          </>
        ),
        filterFn: 'typed',
        sortFn: (a, b, id) => compareValues(a.original.values[id], b.original.values[id], spec),
        sortUndefined: 'last',
        enableGrouping: isGroupable(spec.kind),
        aggregationFn: spec.kind === 'number' ? 'mean' : 'count',
        meta: { spec },
      }),
    )
    return helper.columns([
      helper.accessor((row) => row.name, {
        id: NAME_COLUMN,
        header: () => t('tables.nameColumn'),
        sortFn: (a, b) => a.original.name.localeCompare(b.original.name),
        enableGrouping: false,
        enableColumnFilter: false,
        meta: { spec: null },
      }),
      ...dynamic,
    ])
  }, [specs, language, t])

  const table = useTable({
    features,
    columns,
    data,
    getRowId: (row) => row.path,
    state: { columnFilters, sorting, grouping: groupingState, expanded },
    onColumnFiltersChange: () => undefined,
    onGroupingChange: () => undefined,
    onSortingChange: setSorting,
    onExpandedChange: setExpanded,
    enableMultiSort: true,
    sortDescFirst: false,
    groupedColumnMode: 'reorder',
  })

  const allRows = table.getRowModel().rows
  const visible = allRows.slice(0, limit)
  const matched = table.getFilteredRowModel().rows.length
  const extraColumns = (renderSelect ? 1 : 0) + (renderAction ? 1 : 0)

  const open = (row: TableRow, event: MouseEvent | KeyboardEvent): void => {
    if (onOpenRow === undefined || isInteractive(event.target)) return
    onOpenRow(row)
  }

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="min-h-0 overflow-auto rounded-md border border-border">
        <table className="note-table w-full border-collapse text-sm">
          <thead>
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {renderSelect && <th className="w-8 border-b border-border px-2 py-1.5" aria-hidden="true" />}
                {headerGroup.headers.map((header) => {
                  const { column } = header
                  const sorted = column.getIsSorted()
                  const numeric = column.columnDef.meta?.spec?.kind === 'number'
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      aria-sort={sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : undefined}
                      className={`border-b border-border px-2 py-1.5 font-medium whitespace-nowrap ${numeric ? 'text-right' : 'text-left'}`}
                    >
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 hover:text-accent"
                        onClick={column.getToggleSortingHandler()}
                      >
                        <table.FlexRender header={header} />
                        {sorted === 'asc' && <ArrowUp size={12} aria-label={t('tables.sortAscending')} />}
                        {sorted === 'desc' && <ArrowDown size={12} aria-label={t('tables.sortDescending')} />}
                        {sorted !== false && sorting.length > 1 && (
                          <sup className="text-muted">{column.getSortIndex() + 1}</sup>
                        )}
                      </button>
                    </th>
                  )
                })}
                {renderAction && (
                  <th scope="col" className="border-b border-border px-2 py-1.5 text-left font-medium">
                    {actionHeader}
                  </th>
                )}
              </tr>
            ))}
          </thead>
          <tbody>
            {visible.map((row) => {
              const grouped = row.getIsGrouped()
              return (
                <tr
                  key={row.id}
                  data-clickable={!grouped && onOpenRow !== undefined}
                  data-grouped={grouped || undefined}
                  className={`border-b border-border last:border-b-0 ${grouped ? 'bg-surface-alt/60' : ''}`}
                  tabIndex={!grouped && onOpenRow !== undefined ? 0 : undefined}
                  aria-label={grouped ? undefined : t('tables.openDetails', { name: row.original.name })}
                  onClick={(event) => {
                    if (!grouped) open(row.original, event)
                  }}
                  onKeyDown={(event) => {
                    if (!grouped && event.key === 'Enter' && event.target === event.currentTarget)
                      open(row.original, event)
                  }}
                >
                  {renderSelect && <td className="px-2 py-1">{grouped ? null : renderSelect(row.original)}</td>}
                  {row.getAllCells().map((cell) => {
                    const spec = cell.column.columnDef.meta?.spec ?? null
                    const numeric = spec?.kind === 'number'
                    const tdClass = `px-2 py-1 align-top ${numeric ? 'text-right tabular-nums' : ''}`
                    if (cell.getIsGrouped()) {
                      const value = cell.getValue() as Json | undefined
                      return (
                        <td key={cell.id} className={tdClass}>
                          <button
                            type="button"
                            className="inline-flex items-center gap-1 font-medium"
                            aria-expanded={row.getIsExpanded()}
                            onClick={row.getToggleExpandedHandler()}
                          >
                            {row.getIsExpanded() ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            {value === undefined || value === null ? (
                              <span className="text-muted">{t('tables.blankGroup')}</span>
                            ) : spec ? (
                              <CellValue value={value} spec={spec} />
                            ) : (
                              String(value)
                            )}
                            <span className="font-normal text-muted">
                              {t('tables.groupCount', { count: row.subRows.length })}
                            </span>
                          </button>
                        </td>
                      )
                    }
                    if (cell.getIsAggregated()) {
                      const mean = numeric ? formatMean(cell.column.getAggregationValue({ rows: row.subRows })) : ''
                      return (
                        <td key={cell.id} className={`${tdClass} text-muted`}>
                          {mean !== '' && t('tables.mean', { value: mean })}
                        </td>
                      )
                    }
                    if (cell.getIsPlaceholder()) return <td key={cell.id} className={tdClass} />
                    if (cell.column.id === NAME_COLUMN)
                      return (
                        <td key={cell.id} className={`${tdClass} whitespace-nowrap`}>
                          <NoteLink name={row.original.name} path={row.original.path} />
                        </td>
                      )
                    return (
                      <td key={cell.id} className={tdClass}>
                        {spec && (
                          <CellValue
                            value={row.original.values[cell.column.id]}
                            spec={spec}
                            from={row.original.path}
                            rawRoot={rawRoot}
                          />
                        )}
                      </td>
                    )
                  })}
                  {renderAction && <td className="px-2 py-1">{grouped ? null : renderAction(row.original)}</td>}
                </tr>
              )
            })}
            {visible.length === 0 && (
              <tr>
                <td colSpan={columns.length + extraColumns} className="px-2 py-6 text-center text-muted">
                  {t('tables.noMatches')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-3 text-xs text-muted">
        <span>{t('tables.rowsCount', { shown: matched, total: rows.length })}</span>
        {allRows.length > limit && (
          <button
            type="button"
            className={buttonClass.secondary}
            onClick={() => setLimit((current) => current + PAGE_ROWS)}
          >
            {t('tables.showMore')}
          </button>
        )}
      </div>
    </div>
  )
}
