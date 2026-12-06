// The LineageFilter inputs of the Lineage toolbar (06 8.1).

import { X } from 'lucide-react'
import { useState } from 'react'
import type { LineageDirection, LineageGraph } from '@/api/types'
import { NoteCombobox } from '@/components/common/NoteCombobox'
import { iconButtonClass, inputClass } from '@/components/common/styles'
import { MAX_DEPTH, MIN_DEPTH, type FilterInputs } from '@/components/lineage/filter'
import { localize, useLanguage, useT } from '@/i18n'

export type LineageFilterBarProps = {
  inputs: FilterInputs
  onChange: (inputs: FilterInputs) => void
  /** The profile's columns, from the last graph. */
  columns: LineageGraph['columns']
  root: string | null
  onRootChange: (root: string | null) => void
}

const DIRECTIONS: readonly LineageDirection[] = ['both', 'ancestors', 'descendants']

function basename(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1).replace(/\.md$/i, '')
}

export function LineageFilterBar({ inputs, onChange, columns, root, onRootChange }: LineageFilterBarProps) {
  const t = useT()
  const language = useLanguage()
  const [rootText, setRootText] = useState('')
  const set = (patch: Partial<FilterInputs>): void => onChange({ ...inputs, ...patch })
  const toggleType = (type: string): void =>
    set({
      types: inputs.types.includes(type) ? inputs.types.filter((other) => other !== type) : [...inputs.types, type],
    })
  const directionLabel = (direction: LineageDirection): string =>
    direction === 'both'
      ? t('lineage.directionBoth')
      : direction === 'ancestors'
        ? t('lineage.directionAncestors')
        : t('lineage.directionDescendants')

  return (
    <div role="group" aria-label={t('lineage.filterLabel')} className="flex flex-wrap items-end gap-3">
      {columns.length > 0 && (
        <fieldset className="flex flex-wrap items-center gap-2">
          <legend className="mb-1 text-xs text-muted">{t('lineage.filterTypes')}</legend>
          {columns.map((column) => (
            <label key={column.type} className="inline-flex items-center gap-1 text-sm text-fg">
              <input
                type="checkbox"
                checked={inputs.types.includes(column.type)}
                onChange={() => toggleType(column.type)}
              />
              {localize(column.label, language) || column.type}
            </label>
          ))}
        </fieldset>
      )}
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('lineage.filterStatuses')}
        <input
          className={`${inputClass} w-36`}
          value={inputs.statuses}
          placeholder={t('lineage.filterStatusesPlaceholder')}
          onChange={(event) => set({ statuses: event.target.value })}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('lineage.filterQuery')}
        <input
          type="search"
          className={`${inputClass} w-36`}
          value={inputs.q}
          onChange={(event) => set({ q: event.target.value })}
        />
      </label>
      <div className="flex flex-col gap-1 text-xs text-muted">
        <span aria-hidden="true">{t('lineage.filterRoot')}</span>
        {root === null ? (
          <NoteCombobox
            label={t('lineage.filterRoot')}
            value={rootText}
            onChange={setRootText}
            onSelect={(hit) => {
              setRootText('')
              onRootChange(hit.path)
            }}
            className="w-48"
          />
        ) : (
          <span className="inline-flex h-[34px] items-center gap-1 rounded-md border border-border px-2 text-sm text-fg">
            <span className="max-w-40 truncate">{t('lineage.filterRootCurrent', { name: basename(root) })}</span>
            <button
              type="button"
              className={`${iconButtonClass} size-6`}
              aria-label={t('lineage.filterRootClear')}
              title={t('lineage.filterRootClear')}
              onClick={() => onRootChange(null)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </span>
        )}
      </div>
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('lineage.filterDirection')}
        <select
          className={`${inputClass} w-32`}
          value={inputs.direction}
          disabled={root === null}
          onChange={(event) => set({ direction: event.target.value as LineageDirection })}
        >
          {DIRECTIONS.map((direction) => (
            <option key={direction} value={direction}>
              {directionLabel(direction)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('lineage.filterDepth')}
        <input
          type="number"
          min={MIN_DEPTH}
          max={MAX_DEPTH}
          className={`${inputClass} w-20`}
          value={inputs.depth}
          disabled={root === null}
          onChange={(event) => set({ depth: Number(event.target.value) })}
        />
      </label>
      <label className="inline-flex items-center gap-1 pb-1.5 text-sm text-fg">
        <input
          type="checkbox"
          checked={inputs.includePpt}
          onChange={(event) => set({ includePpt: event.target.checked })}
        />
        {t('lineage.filterIncludePpt')}
      </label>
    </div>
  )
}
