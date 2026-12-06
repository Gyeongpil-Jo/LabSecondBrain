// "검색" tab of the Workspace (06 6.2). Text mode: GET /api/search with a
// 250 ms delay. Property mode: {field, op, value} rows as TableQuery.filters.

import { useQuery } from '@tanstack/react-query'
import { Plus, X } from 'lucide-react'
import { useId, useState } from 'react'
import { keys } from '@/api/keys'
import { searchNotes } from '@/api/notes'
import { queryTable } from '@/api/tables'
import type { SearchParams, TableFilter, TableFilterOp, TableQuery } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { buttonClass, iconButtonClass, inputClass } from '@/components/common/styles'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { parseFilterValue, splitSnippet } from '@/components/workspace/workspaceModel'
import { useT } from '@/i18n'

/** 06 6.2: text search waits 250 ms after typing. */
export const SEARCH_DELAY_MS = 250
const QUERY_MAX_CHARS = 200
const RESULT_LIMIT = 50
const PROPERTY_RESULT_LIMIT = 200

const FILTER_OPS: readonly TableFilterOp[] = ['eq', 'ne', 'lt', 'le', 'gt', 'ge', 'contains', 'exists']

type FilterRow = { id: number; field: string; op: TableFilterOp; value: string }

function splitList(text: string): string[] | undefined {
  const items = text
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item !== '')
  return items.length === 0 ? undefined : items
}

export function SearchPanel({ initialQuery = '' }: { initialQuery?: string }) {
  const t = useT()
  const [mode, setMode] = useState<'text' | 'properties'>('text')
  return (
    <div className="flex flex-col gap-2 p-3">
      <div
        role="radiogroup"
        aria-label={t('workspace.searchMode')}
        className="inline-flex self-start rounded-md border border-border"
      >
        {(['text', 'properties'] as const).map((item) => (
          <button
            key={item}
            type="button"
            role="radio"
            aria-checked={mode === item}
            className={`px-3 py-1 text-sm ${mode === item ? 'bg-surface-alt font-medium text-fg' : 'text-muted hover:text-fg'}`}
            onClick={() => setMode(item)}
          >
            {item === 'text' ? t('workspace.searchText') : t('workspace.searchProperties')}
          </button>
        ))}
      </div>
      {mode === 'text' ? <TextSearch initialQuery={initialQuery} /> : <PropertySearch />}
    </div>
  )
}

function TextSearch({ initialQuery }: { initialQuery: string }) {
  const t = useT()
  const gates = useFeatureGates()
  const id = useId()
  const [q, setQ] = useState(initialQuery)
  const [matchMode, setMatchMode] = useState<'all' | 'any'>('all')
  const [types, setTypes] = useState('')
  const [folder, setFolder] = useState('')
  const query = useDebouncedValue(q.trim().slice(0, QUERY_MAX_CHARS), SEARCH_DELAY_MS)
  const params: SearchParams = {
    q: query,
    mode: matchMode,
    types: splitList(types),
    folder: folder.trim() === '' ? undefined : folder.trim(),
    limit: RESULT_LIMIT,
  }
  const results = useQuery({
    queryKey: keys.search(params),
    queryFn: ({ signal }) => searchNotes(params, signal),
    enabled: query !== '' && gates.index === null,
  })
  return (
    <div className="flex flex-col gap-2">
      <input
        type="search"
        aria-label={t('workspace.searchQuery')}
        placeholder={t('workspace.searchPlaceholder')}
        className={inputClass}
        value={q}
        maxLength={QUERY_MAX_CHARS}
        onChange={(event) => setQ(event.target.value)}
      />
      <details className="text-xs text-muted">
        <summary className="cursor-pointer">{t('workspace.searchOptions')}</summary>
        <div className="mt-2 flex flex-col gap-2">
          <label className="flex flex-col gap-1" htmlFor={`${id}-mode`}>
            {t('workspace.matchMode')}
            <select
              id={`${id}-mode`}
              className={inputClass}
              value={matchMode}
              onChange={(event) => setMatchMode(event.target.value === 'any' ? 'any' : 'all')}
            >
              <option value="all">{t('workspace.matchAll')}</option>
              <option value="any">{t('workspace.matchAny')}</option>
            </select>
          </label>
          <label className="flex flex-col gap-1" htmlFor={`${id}-types`}>
            {t('workspace.typesFilter')}
            <input id={`${id}-types`} className={inputClass} value={types} onChange={(e) => setTypes(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1" htmlFor={`${id}-folder`}>
            {t('workspace.folderFilter')}
            <input
              id={`${id}-folder`}
              className={inputClass}
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
            />
          </label>
        </div>
      </details>
      {gates.index !== null && <p className="text-sm text-muted">{gates.index}</p>}
      {query === '' && gates.index === null && <p className="text-sm text-muted">{t('workspace.searchHint')}</p>}
      {results.isError && <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />}
      {results.isSuccess && (
        <>
          <p className="text-xs text-muted" role="status">
            {t('workspace.resultsTotal', { count: results.data.total })}
          </p>
          <ul className="flex flex-col gap-2">
            {results.data.items.map((hit) => (
              <li key={hit.path} className="flex flex-col gap-0.5" data-testid="search-hit">
                <NoteLink name={hit.name} path={hit.path} className="text-sm font-medium">
                  {hit.title || hit.name}
                </NoteLink>
                <span className="truncate font-mono text-xs text-muted">{hit.path}</span>
                <p className="text-xs text-fg">
                  {splitSnippet(hit.snippet).map((part, index) =>
                    part.mark ? (
                      <mark key={index} className="bg-mark text-fg">
                        {part.text}
                      </mark>
                    ) : (
                      <span key={index}>{part.text}</span>
                    ),
                  )}
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function PropertySearch() {
  const t = useT()
  const gates = useFeatureGates()
  const [rows, setRows] = useState<FilterRow[]>([{ id: 0, field: '', op: 'eq', value: '' }])
  const [type, setType] = useState('')
  const [submitted, setSubmitted] = useState<TableQuery | null>(null)
  const results = useQuery({
    queryKey: keys.tableQuery(submitted ?? { type: null }),
    queryFn: ({ signal }) => queryTable(submitted ?? { type: null }, signal),
    enabled: submitted !== null && gates.index === null,
  })
  const update = (id: number, patch: Partial<FilterRow>): void =>
    setRows((previous) => previous.map((row) => (row.id === id ? { ...row, ...patch } : row)))
  const submit = (): void => {
    const filters: TableFilter[] = rows
      .filter((row) => row.field.trim() !== '')
      .map((row) => ({
        field: row.field.trim(),
        op: row.op,
        value: row.op === 'exists' ? true : parseFilterValue(row.value),
      }))
    setSubmitted({
      type: type.trim() === '' ? null : type.trim(),
      filters,
      limit: PROPERTY_RESULT_LIMIT,
    })
  }
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <input
        aria-label={t('workspace.propertyType')}
        placeholder={t('workspace.propertyTypePlaceholder')}
        className={inputClass}
        value={type}
        onChange={(event) => setType(event.target.value)}
      />
      {rows.map((row) => (
        <div key={row.id} className="flex items-center gap-1" data-testid="filter-row">
          <input
            aria-label={t('workspace.filterField')}
            placeholder={t('workspace.filterField')}
            className={inputClass}
            value={row.field}
            onChange={(event) => update(row.id, { field: event.target.value })}
          />
          <select
            aria-label={t('workspace.filterOp')}
            className={`${inputClass} w-auto`}
            value={row.op}
            onChange={(event) => update(row.id, { op: event.target.value as TableFilterOp })}
          >
            {FILTER_OPS.map((op) => (
              <option key={op} value={op}>
                {op}
              </option>
            ))}
          </select>
          {row.op !== 'exists' && (
            <input
              aria-label={t('workspace.filterValue')}
              placeholder={t('workspace.filterValue')}
              className={inputClass}
              value={row.value}
              onChange={(event) => update(row.id, { value: event.target.value })}
            />
          )}
          <button
            type="button"
            className={iconButtonClass}
            aria-label={t('workspace.removeFilter')}
            disabled={rows.length === 1}
            onClick={() => setRows((previous) => previous.filter((item) => item.id !== row.id))}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      ))}
      <div className="flex gap-2">
        <button
          type="button"
          className={buttonClass.ghost}
          onClick={() =>
            setRows((previous) => [
              ...previous,
              { id: Math.max(...previous.map((row) => row.id)) + 1, field: '', op: 'eq', value: '' },
            ])
          }
        >
          <Plus size={14} aria-hidden="true" />
          {t('workspace.addFilter')}
        </button>
        <button
          type="submit"
          className={buttonClass.secondary}
          disabled={gates.index !== null}
          title={gates.index ?? undefined}
        >
          {t('workspace.runSearch')}
        </button>
      </div>
      {results.isError && <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />}
      {results.isSuccess && (
        <>
          <p className="text-xs text-muted" role="status">
            {t('workspace.resultsTotal', { count: results.data.total })}
          </p>
          <ul className="flex flex-col gap-1">
            {results.data.rows.map((row) => (
              <li key={row.path} className="flex flex-col" data-testid="property-hit">
                <NoteLink name={row.name} path={row.path} className="text-sm" />
                <span className="truncate font-mono text-xs text-muted">{row.path}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </form>
  )
}
