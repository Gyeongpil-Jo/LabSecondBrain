// Pure helpers behind the Tables screen (06 9.2): column kinds and specs from
// the field declarations, typed filters, the comparison that keeps blank and
// uncertain values last in both directions, and the conversion of screen
// filters into the server operators of 05 3.8. No React, no table library.

import type { Json, JsonObject, LocalizedText, TableColumn, TableFilter } from '@/api/types'

/** The mark fill_required writes into an empty required field (01 3.1). */
export const UNCERTAIN = '⟦?⟧'

export type ColumnKind = 'number' | 'boolean' | 'date' | 'enum' | 'link' | 'list' | 'text'

/** CanvasPresetColor of a status value: "1".."6" (01 2.3 status_colors). */
export type StatusColors = Readonly<Record<string, string>>

/** Everything the table needs to know about one column. */
export type ColumnSpec = {
  key: string
  /** `TableResult.columns[].type` as sent. */
  type: string
  kind: ColumnKind
  label: LocalizedText
  unit: string | null
  /** Declared enum values in declaration order; sorting follows it. */
  enumOrder: readonly string[] | null
  /** Only on the `status` column of an entity with status_colors. */
  statusColors: StatusColors | null
}

/** The part of a ColumnSpec that sorting reads. */
export type SortSpec = Pick<ColumnSpec, 'kind' | 'enumOrder'>

const KIND_BY_TYPE: Readonly<Record<string, ColumnKind>> = {
  number: 'number',
  integer: 'number',
  real: 'number',
  float: 'number',
  bool: 'boolean',
  boolean: 'boolean',
  date: 'date',
  datetime: 'date',
  enum: 'enum',
  link: 'link',
  link_list: 'link',
  list: 'list',
}

/** 06 9.2 table: `text`, `path`, `unsupported` and anything unknown are text. */
export function columnKind(column: { type: string }): ColumnKind {
  return KIND_BY_TYPE[column.type] ?? 'text'
}

/** Kinds a user can group by (06 9.2). */
export function isGroupable(kind: ColumnKind): boolean {
  return kind === 'enum' || kind === 'boolean' || kind === 'link' || kind === 'text'
}

// ---------------------------------------------------------------------------
// Values

export function isUncertain(value: Json | undefined): boolean {
  return value === UNCERTAIN
}

/** 01 3.1: a missing key, null, "", [] and ⟦?⟧ are all blank. */
export function isBlank(value: Json | undefined): boolean {
  if (value === undefined || value === null || value === '' || value === UNCERTAIN) return true
  return Array.isArray(value) && value.length === 0
}

const WIKILINK = /\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]/g

function targetsOfString(text: string): string[] {
  if (text === UNCERTAIN) return []
  const found = [...text.matchAll(WIKILINK)].map((match) => (match[1] ?? '').trim()).filter((name) => name !== '')
  if (found.length > 0) return found
  const plain = text.trim()
  return plain === '' ? [] : [plain]
}

/** Note names a link cell points at: `"[[A|a]]"` gives `['A']`, `["[[A]]", "[[B#h]]"]` gives `['A', 'B']`. */
export function linkTargets(value: Json | undefined): string[] {
  if (typeof value === 'string') return targetsOfString(value)
  if (Array.isArray(value)) return value.flatMap((item) => (typeof item === 'string' ? targetsOfString(item) : []))
  return []
}

/** Items of a list cell as strings. */
function listItems(value: Json | undefined): string[] {
  if (Array.isArray(value)) return value.filter((item) => !isBlank(item)).map((item) => scalarText(item))
  return isBlank(value) ? [] : [scalarText(value ?? null)]
}

function scalarText(value: Json): string {
  if (value === null) return ''
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** Plain text of a cell for display, grouping and text filters. */
export function cellText(value: Json | undefined, kind: ColumnKind): string {
  if (value === undefined || value === null) return ''
  if (kind === 'link') {
    const targets = linkTargets(value)
    if (targets.length > 0) return targets.join(', ')
  }
  if (Array.isArray(value)) return value.map((item) => scalarText(item)).join(', ')
  return scalarText(value)
}

/**
 * The value the table library sees for a cell: undefined for blank and
 * uncertain values (its `sortUndefined: 'last'` only knows undefined), a
 * number or boolean as is, and text otherwise. Grouping uses it as the key.
 */
export function cellKey(value: Json | undefined, kind: ColumnKind): string | number | boolean | undefined {
  if (isBlank(value)) return undefined
  if (kind === 'number') return typeof value === 'number' ? value : undefined
  if (kind === 'boolean') return typeof value === 'boolean' ? value : undefined
  return cellText(value, kind)
}

// ---------------------------------------------------------------------------
// Filters (06 9.2)

export type NumberRange = readonly [min: number | null, max: number | null]
export type DateRange = readonly [from: string | null, to: string | null]

/** One filter per column; filters of different columns combine with AND. */
export type FilterValue =
  | { kind: 'number'; range: NumberRange }
  | { kind: 'boolean'; value: boolean }
  | { kind: 'date'; range: DateRange }
  | { kind: 'enum'; anyOf: readonly string[] }
  | { kind: 'link'; target: string }
  | { kind: 'list'; anyOf: readonly string[] }
  | { kind: 'text'; contains: string }
  /** "빈 값만" (`only: true`) and "빈 값 제외" (`only: false`), available on every column. */
  | { kind: 'blank'; only: boolean }

export type ColumnFilterEntry = { id: string; value: FilterValue }

/**
 * The router `state` the Overview KPI cards pass to Tables (06 6.3): the type comes in
 * the URL (`?type=`), the filters here as `field` plus a FilterValue of 06 9.2.
 */
export type TablesRouteState = { filters: { field: string; value: { kind: 'enum'; anyOf: string[] } }[] }

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

/** The filters a navigation to Tables carried in its router state; anything malformed is ignored. */
export function routeFilters(state: unknown): ColumnFilterEntry[] {
  if (typeof state !== 'object' || state === null || !('filters' in state) || !Array.isArray(state.filters)) return []
  const entries: ColumnFilterEntry[] = []
  for (const item of state.filters as unknown[]) {
    if (typeof item !== 'object' || item === null) continue
    const { field, value } = item as { field?: unknown; value?: unknown }
    if (typeof field !== 'string' || typeof value !== 'object' || value === null) continue
    const { kind, anyOf } = value as { kind?: unknown; anyOf?: unknown }
    if (kind === 'enum' && isStringArray(anyOf)) entries.push({ id: field, value: { kind: 'enum', anyOf } })
  }
  return entries
}

/** The single predicate behind every column filter. */
export function matchesFilter(value: Json | undefined, filter: FilterValue): boolean {
  if (filter.kind === 'blank') return isBlank(value) === filter.only
  if (isBlank(value)) return false
  switch (filter.kind) {
    case 'number': {
      if (typeof value !== 'number') return false
      const [min, max] = filter.range
      return (min === null || value >= min) && (max === null || value <= max)
    }
    case 'boolean':
      return value === filter.value
    case 'date': {
      if (typeof value !== 'string') return false
      const day = value.slice(0, 10)
      const [from, to] = filter.range
      return (from === null || day >= from) && (to === null || day <= to)
    }
    case 'enum':
      return filter.anyOf.length === 0 || (typeof value === 'string' && filter.anyOf.includes(value))
    case 'link': {
      const needle = filter.target.trim().toLowerCase()
      return linkTargets(value).some((target) => target.toLowerCase().includes(needle))
    }
    case 'list':
      return filter.anyOf.length === 0 || listItems(value).some((item) => filter.anyOf.includes(item))
    case 'text':
      return cellText(value, 'text').toLowerCase().includes(filter.contains.toLowerCase())
  }
}

/** True when a filter carries no constraint, so it can be dropped. */
export function isEmptyFilter(filter: FilterValue | undefined): boolean {
  if (filter === undefined) return true
  switch (filter.kind) {
    case 'number':
    case 'date':
      return filter.range[0] === null && filter.range[1] === null
    case 'enum':
    case 'list':
      return filter.anyOf.length === 0
    case 'link':
      return filter.target.trim() === ''
    case 'text':
      return filter.contains === ''
    case 'boolean':
    case 'blank':
      return false
  }
}

/** AND of every filter over one row's values. */
export function matchesFilters(values: Readonly<Record<string, Json>>, filters: readonly ColumnFilterEntry[]): boolean {
  return filters.every((filter) => isEmptyFilter(filter.value) || matchesFilter(values[filter.id], filter.value))
}

/**
 * The filters that have an exact server operator (05 3.8), for the re-query
 * after a truncated result. The screen still applies every filter afterwards,
 * so a filter without an exact operator is left out rather than approximated:
 * link and text matching are case-insensitive substrings here, multi-value
 * enum and list filters are OR, and day ranges on datetime columns compare
 * differently on the server.
 */
export function toServerFilters(
  filters: readonly ColumnFilterEntry[],
  specs: readonly Pick<ColumnSpec, 'key' | 'type' | 'kind'>[],
): TableFilter[] {
  const out: TableFilter[] = []
  for (const { id, value } of filters) {
    const column = specs.find((candidate) => candidate.key === id)
    if (column === undefined || isEmptyFilter(value)) continue
    switch (value.kind) {
      case 'blank':
        out.push({ field: id, op: 'exists', value: !value.only })
        break
      case 'number':
        if (value.range[0] !== null) out.push({ field: id, op: 'ge', value: value.range[0] })
        if (value.range[1] !== null) out.push({ field: id, op: 'le', value: value.range[1] })
        break
      case 'date':
        if (column.type !== 'date') break
        if (value.range[0] !== null) out.push({ field: id, op: 'ge', value: value.range[0] })
        if (value.range[1] !== null) out.push({ field: id, op: 'le', value: value.range[1] })
        break
      case 'boolean':
        out.push({ field: id, op: 'eq', value: value.value })
        break
      case 'enum':
        if (value.anyOf.length === 1 && value.anyOf[0] !== undefined)
          out.push({ field: id, op: 'eq', value: value.anyOf[0] })
        break
      case 'list':
        if (value.anyOf.length === 1 && value.anyOf[0] !== undefined)
          out.push({ field: id, op: 'contains', value: value.anyOf[0] })
        break
      case 'link':
      case 'text':
        break
    }
  }
  return out
}

// ---------------------------------------------------------------------------
// Sorting

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Ascending comparison of two non-blank values of one column. */
export function compareValues(a: Json | undefined, b: Json | undefined, spec: SortSpec): number {
  switch (spec.kind) {
    case 'number':
      return numberOf(a) - numberOf(b)
    case 'boolean':
      return Number(a === true) - Number(b === true)
    case 'date':
      return compareStrings(cellText(a, 'date'), cellText(b, 'date'))
    case 'enum': {
      const order = spec.enumOrder ?? []
      const rank = (value: Json | undefined): number => {
        const index = typeof value === 'string' ? order.indexOf(value) : -1
        return index === -1 ? order.length : index
      }
      return rank(a) - rank(b) || collator.compare(cellText(a, 'enum'), cellText(b, 'enum'))
    }
    case 'link':
      return collator.compare(linkTargets(a)[0] ?? '', linkTargets(b)[0] ?? '')
    case 'list':
    case 'text':
      return cellText(a, spec.kind).localeCompare(cellText(b, spec.kind))
  }
}

function numberOf(value: Json | undefined): number {
  return typeof value === 'number' ? value : Number.NaN
}

function compareStrings(a: string, b: string): number {
  if (a === b) return 0
  return a < b ? -1 : 1
}

/** Blank or not comparable within its kind: always sorted after the values. */
export function sortsLast(value: Json | undefined, spec: SortSpec): boolean {
  if (isBlank(value)) return true
  if (spec.kind === 'number') return typeof value !== 'number'
  if (spec.kind === 'boolean') return typeof value !== 'boolean'
  return false
}

export type SortEntry = { id: string; desc: boolean }

/**
 * Stable multi-key sort. Blank and uncertain values come last whatever the
 * direction; ties keep the input order. Used by the preset tables; NoteTable
 * gets the same order from the table library through `cellKey` and
 * `compareValues`.
 */
export function sortRows<R>(
  rows: readonly R[],
  sorting: readonly SortEntry[],
  valueOf: (row: R, id: string) => Json | undefined,
  specOf: (id: string) => SortSpec,
): R[] {
  const indexed = rows.map((row, index) => ({ row, index }))
  indexed.sort((left, right) => {
    for (const { id, desc } of sorting) {
      const spec = specOf(id)
      const a = valueOf(left.row, id)
      const b = valueOf(right.row, id)
      const aLast = sortsLast(a, spec)
      const bLast = sortsLast(b, spec)
      if (aLast && bLast) continue
      if (aLast !== bLast) return aLast ? 1 : -1
      const order = compareValues(a, b, spec)
      if (order !== 0) return desc ? -order : order
    }
    return left.index - right.index
  })
  return indexed.map((entry) => entry.row)
}

// ---------------------------------------------------------------------------
// Profile snapshot (05 3.12: GET /api/profiles/{id} `profile`)

export type EntityProfile = {
  /** Declared enum values per field key, in declaration order. */
  enumValues: Readonly<Record<string, readonly string[]>>
  statusColors: StatusColors | null
}

/** The analysis block of 01 2.5, as far as the screens need it (Tables, the Overview KPI cards). */
export type AnalysisBlock = {
  entity: string
  stateField: string
  pendingValue: string
  doneValue: string | null
  qualityField: string | null
}

function asObject(value: Json | undefined): JsonObject | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value : null
}

function asString(value: Json | undefined): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function enumValuesOf(values: Json | undefined): string[] {
  if (!Array.isArray(values)) return []
  return values.flatMap((item) => {
    if (typeof item === 'string') return [item]
    const value = asString(asObject(item)?.value)
    return value === null ? [] : [value]
  })
}

/** Enum orders and status colours of one entity type, or null when the profile does not declare it. */
export function readEntityProfile(profile: JsonObject | null | undefined, type: string | null): EntityProfile | null {
  if (profile === null || profile === undefined || type === null) return null
  const entity = asObject(asObject(profile.entities)?.[type])
  if (entity === null) return null
  const enumValues: Record<string, readonly string[]> = {}
  const fields = Array.isArray(entity.fields) ? entity.fields : []
  for (const raw of fields) {
    const field = asObject(raw)
    const key = asString(field?.key)
    if (field === null || key === null) continue
    const values = enumValuesOf(field.values)
    if (values.length > 0) enumValues[key] = values
  }
  const statusEnum = enumValuesOf(entity.status_enum)
  if (statusEnum.length > 0) enumValues.status = statusEnum
  const colorsRaw = asObject(entity.status_colors)
  let statusColors: Record<string, string> | null = null
  if (colorsRaw !== null) {
    statusColors = {}
    for (const [value, color] of Object.entries(colorsRaw)) {
      const text = typeof color === 'number' ? String(color) : asString(color)
      if (text !== null) statusColors[value] = text
    }
  }
  return { enumValues, statusColors }
}

export function readAnalysisBlock(profile: JsonObject | null | undefined): AnalysisBlock | null {
  const analysis = asObject(profile?.analysis)
  if (analysis === null) return null
  const entity = asString(analysis.entity)
  const stateField = asString(analysis.state_field)
  const pendingValue = asString(analysis.pending_value)
  if (entity === null || stateField === null || pendingValue === null) return null
  return {
    entity,
    stateField,
    pendingValue,
    doneValue: asString(analysis.done_value),
    qualityField: asString(analysis.quality_field),
  }
}

/** Column specs in the order of `TableResult.columns`, enriched from the entity declaration. */
export function buildColumnSpecs(columns: readonly TableColumn[], entity: EntityProfile | null): ColumnSpec[] {
  return columns.map((column) => {
    const kind = columnKind(column)
    const enumOrder = kind === 'enum' ? (entity?.enumValues[column.key] ?? null) : null
    const statusColors = column.key === 'status' ? (entity?.statusColors ?? null) : null
    return {
      key: column.key,
      type: column.type,
      kind,
      label: column.label,
      unit: column.unit,
      enumOrder,
      statusColors,
    }
  })
}

/** Options of an enum or list filter: declared values first, then the others seen in the rows, sorted. */
export function distinctValues(
  rows: readonly Readonly<Record<string, Json>>[],
  spec: Pick<ColumnSpec, 'key' | 'kind' | 'enumOrder'>,
): string[] {
  const declared = spec.enumOrder ?? []
  const seen = new Set<string>()
  for (const values of rows) {
    const value = values[spec.key]
    for (const item of spec.kind === 'list' ? listItems(value) : isBlank(value) ? [] : [cellText(value, spec.kind)])
      if (!declared.includes(item)) seen.add(item)
  }
  return [...declared, ...[...seen].sort((a, b) => collator.compare(a, b))]
}
