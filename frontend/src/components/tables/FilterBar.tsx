// Filters, column picker and grouping above the entity table (06 9.2). One
// filter per column, all combined with AND; every filter can also be switched
// to "blank only" or "not blank".

import { X } from 'lucide-react'
import { useMemo } from 'react'
import type { TableRow } from '@/api/types'
import { buttonClass, iconButtonClass, inputClass } from '@/components/common/styles'
import { localize, useLanguage, useT } from '@/i18n'
import {
  distinctValues,
  isGroupable,
  type ColumnFilterEntry,
  type ColumnKind,
  type ColumnSpec,
  type FilterValue,
} from '@/lib/columns'

const SMALL_INPUT = `${inputClass} w-28 py-1 text-xs`
const POPOVER =
  'absolute z-20 mt-1 max-h-72 min-w-48 overflow-auto rounded-md border border-border bg-surface p-2 shadow-lg'

/** The empty value filter a column starts with. */
export function defaultFilter(kind: ColumnKind): FilterValue {
  switch (kind) {
    case 'number':
      return { kind: 'number', range: [null, null] }
    case 'boolean':
      return { kind: 'boolean', value: true }
    case 'date':
      return { kind: 'date', range: [null, null] }
    case 'enum':
      return { kind: 'enum', anyOf: [] }
    case 'list':
      return { kind: 'list', anyOf: [] }
    case 'link':
      return { kind: 'link', target: '' }
    case 'text':
      return { kind: 'text', contains: '' }
  }
}

function toNumberOrNull(text: string): number | null {
  if (text.trim() === '') return null
  const value = Number(text)
  return Number.isFinite(value) ? value : null
}

export type FilterBarProps = {
  /** Every column of the result, in order. */
  specs: readonly ColumnSpec[]
  /** Keys of the shown columns. */
  visible: readonly string[]
  onVisibleChange: (keys: string[]) => void
  filters: readonly ColumnFilterEntry[]
  onFiltersChange: (filters: ColumnFilterEntry[]) => void
  grouping: readonly string[]
  onGroupingChange: (keys: string[]) => void
  /** The loaded rows; enum and list filters offer their distinct values. */
  rows: readonly TableRow[]
}

export function FilterBar({
  specs,
  visible,
  onVisibleChange,
  filters,
  onFiltersChange,
  grouping,
  onGroupingChange,
  rows,
}: FilterBarProps) {
  const t = useT()
  const language = useLanguage()
  const labelOf = (spec: ColumnSpec): string => localize(spec.label, language) || spec.key
  const shown = specs.filter((spec) => visible.includes(spec.key))
  const addable = shown.filter((spec) => !filters.some((filter) => filter.id === spec.key))
  const groupable = shown.filter((spec) => isGroupable(spec.kind))

  const setFilter = (id: string, value: FilterValue): void =>
    onFiltersChange(filters.map((filter) => (filter.id === id ? { id, value } : filter)))
  const removeFilter = (id: string): void => onFiltersChange(filters.filter((filter) => filter.id !== id))

  const toggleColumn = (key: string): void => {
    if (visible.includes(key)) {
      onVisibleChange(visible.filter((item) => item !== key))
      if (filters.some((filter) => filter.id === key)) removeFilter(key)
      if (grouping.includes(key)) onGroupingChange(grouping.filter((item) => item !== key))
    } else {
      onVisibleChange(specs.map((spec) => spec.key).filter((item) => item === key || visible.includes(item)))
    }
  }

  const toggleGroup = (key: string): void =>
    onGroupingChange(grouping.includes(key) ? grouping.filter((item) => item !== key) : [...grouping, key])

  return (
    <div className="flex flex-col gap-2" role="group" aria-label={t('tables.filters')}>
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label={t('tables.addFilter')}
          className={`${inputClass} w-auto py-1 text-xs`}
          value=""
          onChange={(event) => {
            const spec = shown.find((item) => item.key === event.target.value)
            if (spec !== undefined) onFiltersChange([...filters, { id: spec.key, value: defaultFilter(spec.kind) }])
          }}
        >
          <option value="">{t('tables.addFilter')}</option>
          {addable.map((spec) => (
            <option key={spec.key} value={spec.key}>
              {labelOf(spec)}
            </option>
          ))}
        </select>

        <details className="relative">
          <summary
            className={`${buttonClass.secondary} cursor-pointer list-none py-1 text-xs`}
            title={t('tables.columnsHint')}
          >
            {t('tables.columns')} ({shown.length}/{specs.length})
          </summary>
          <div className={POPOVER}>
            {specs.map((spec) => (
              <label key={spec.key} className="flex items-center gap-2 px-1 py-0.5 text-xs">
                <input type="checkbox" checked={visible.includes(spec.key)} onChange={() => toggleColumn(spec.key)} />
                {labelOf(spec)}
              </label>
            ))}
          </div>
        </details>

        <details className="relative">
          <summary className={`${buttonClass.secondary} cursor-pointer list-none py-1 text-xs`}>
            {t('tables.groupBy')}
            {grouping.length > 0 &&
              `: ${grouping
                .map((key) => specs.find((spec) => spec.key === key))
                .filter((spec): spec is ColumnSpec => spec !== undefined)
                .map(labelOf)
                .join(', ')}`}
          </summary>
          <div className={POPOVER}>
            {groupable.length === 0 && <p className="px-1 text-xs text-muted">{t('tables.noGrouping')}</p>}
            {groupable.map((spec) => (
              <label key={spec.key} className="flex items-center gap-2 px-1 py-0.5 text-xs">
                <input type="checkbox" checked={grouping.includes(spec.key)} onChange={() => toggleGroup(spec.key)} />
                {labelOf(spec)}
              </label>
            ))}
          </div>
        </details>

        {filters.length > 0 && (
          <button type="button" className={`${buttonClass.ghost} py-1 text-xs`} onClick={() => onFiltersChange([])}>
            {t('tables.clearFilters')}
          </button>
        )}
      </div>

      {filters.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {filters.map((filter) => {
            const spec = specs.find((item) => item.key === filter.id)
            if (spec === undefined) return null
            return (
              <li
                key={filter.id}
                className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-2 py-1"
              >
                <span className="text-xs font-medium">{labelOf(spec)}</span>
                <FilterEditor
                  spec={spec}
                  label={labelOf(spec)}
                  value={filter.value}
                  rows={rows}
                  onChange={(value) => setFilter(filter.id, value)}
                />
                <button
                  type="button"
                  className={`${iconButtonClass} size-6`}
                  aria-label={t('tables.removeFilter', { column: labelOf(spec) })}
                  onClick={() => removeFilter(filter.id)}
                >
                  <X size={12} aria-hidden="true" />
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

type FilterEditorProps = {
  spec: ColumnSpec
  label: string
  value: FilterValue
  rows: readonly TableRow[]
  onChange: (value: FilterValue) => void
}

type Mode = 'value' | 'blankOnly' | 'notBlank'

function FilterEditor({ spec, label, value, rows, onChange }: FilterEditorProps) {
  const t = useT()
  const mode: Mode = value.kind !== 'blank' ? 'value' : value.only ? 'blankOnly' : 'notBlank'
  const values = useMemo(() => rows.map((row) => row.values), [rows])
  const options = useMemo(
    () => (spec.kind === 'enum' || spec.kind === 'list' ? distinctValues(values, spec) : []),
    [values, spec],
  )

  return (
    <>
      <select
        aria-label={t('tables.filterMode', { column: label })}
        className={`${inputClass} w-auto py-1 text-xs`}
        value={mode}
        onChange={(event) => {
          const next = event.target.value as Mode
          if (next === 'value') onChange(defaultFilter(spec.kind))
          else onChange({ kind: 'blank', only: next === 'blankOnly' })
        }}
      >
        <option value="value">{t('tables.modeValue')}</option>
        <option value="blankOnly">{t('tables.modeBlankOnly')}</option>
        <option value="notBlank">{t('tables.modeNotBlank')}</option>
      </select>
      {value.kind !== 'blank' && <ValueInput label={label} value={value} options={options} onChange={onChange} />}
    </>
  )
}

type ValueInputProps = {
  label: string
  value: Exclude<FilterValue, { kind: 'blank' }>
  options: readonly string[]
  onChange: (value: FilterValue) => void
}

function ValueInput({ label, value, options, onChange }: ValueInputProps) {
  const t = useT()
  switch (value.kind) {
    case 'number': {
      const [min, max] = value.range
      return (
        <>
          <input
            type="number"
            className={SMALL_INPUT}
            aria-label={t('tables.min', { column: label })}
            placeholder="min"
            value={min ?? ''}
            onChange={(event) => onChange({ kind: 'number', range: [toNumberOrNull(event.target.value), max] })}
          />
          <span className="text-xs text-muted">–</span>
          <input
            type="number"
            className={SMALL_INPUT}
            aria-label={t('tables.max', { column: label })}
            placeholder="max"
            value={max ?? ''}
            onChange={(event) => onChange({ kind: 'number', range: [min, toNumberOrNull(event.target.value)] })}
          />
        </>
      )
    }
    case 'date': {
      const [from, to] = value.range
      return (
        <>
          <input
            type="date"
            className={SMALL_INPUT}
            aria-label={t('tables.from', { column: label })}
            value={from ?? ''}
            onChange={(event) => onChange({ kind: 'date', range: [event.target.value || null, to] })}
          />
          <span className="text-xs text-muted">–</span>
          <input
            type="date"
            className={SMALL_INPUT}
            aria-label={t('tables.to', { column: label })}
            value={to ?? ''}
            onChange={(event) => onChange({ kind: 'date', range: [from, event.target.value || null] })}
          />
        </>
      )
    }
    case 'boolean':
      return (
        <select
          aria-label={t('tables.booleanOf', { column: label })}
          className={`${inputClass} w-auto py-1 text-xs`}
          value={String(value.value)}
          onChange={(event) => onChange({ kind: 'boolean', value: event.target.value === 'true' })}
        >
          <option value="true">{t('tables.yes')}</option>
          <option value="false">{t('tables.no')}</option>
        </select>
      )
    case 'enum':
    case 'list': {
      const kind = value.kind
      const toggle = (option: string): void =>
        onChange({
          kind,
          anyOf: value.anyOf.includes(option)
            ? value.anyOf.filter((item) => item !== option)
            : [...value.anyOf, option],
        })
      return (
        <span role="group" aria-label={t('tables.valuesOf', { column: label })} className="flex flex-wrap gap-1.5">
          {options.map((option) => (
            <label key={option} className="flex items-center gap-1 text-xs">
              <input type="checkbox" checked={value.anyOf.includes(option)} onChange={() => toggle(option)} />
              {option}
            </label>
          ))}
        </span>
      )
    }
    case 'link':
      return (
        <input
          className={SMALL_INPUT}
          aria-label={t('tables.linksTo', { column: label })}
          value={value.target}
          onChange={(event) => onChange({ kind: 'link', target: event.target.value })}
        />
      )
    case 'text':
      return (
        <input
          className={SMALL_INPUT}
          aria-label={t('tables.contains', { column: label })}
          value={value.contains}
          onChange={(event) => onChange({ kind: 'text', contains: event.target.value })}
        />
      )
  }
}
