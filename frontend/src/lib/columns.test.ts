import type { Json, TableColumn } from '@/api/types'
import {
  UNCERTAIN,
  buildColumnSpecs,
  cellText,
  columnKind,
  distinctValues,
  isBlank,
  isEmptyFilter,
  isGroupable,
  linkTargets,
  matchesFilter,
  matchesFilters,
  readAnalysisBlock,
  readEntityProfile,
  routeFilters,
  sortRows,
  toServerFilters,
  type ColumnSpec,
  type FilterValue,
} from '@/lib/columns'

function column(key: string, type: string, overrides: Partial<TableColumn> = {}): TableColumn {
  return { key, type, label: { ko: key, en: key }, unit: null, declared: true, ...overrides }
}

function spec(key: string, kind: ColumnSpec['kind'], overrides: Partial<ColumnSpec> = {}): ColumnSpec {
  return {
    key,
    type: kind,
    kind,
    label: { ko: key, en: key },
    unit: null,
    enumOrder: null,
    statusColors: null,
    ...overrides,
  }
}

type Row = { name: string; values: Record<string, Json> }
const valueOf = (row: Row, id: string): Json | undefined => row.values[id]

describe('columnKind', () => {
  it('test_column_kind_maps_every_property_type', () => {
    const kinds = ['number', 'bool', 'date', 'datetime', 'enum', 'link', 'link_list', 'list', 'text', 'path']
    expect(kinds.map((type) => columnKind({ type }))).toEqual([
      'number',
      'boolean',
      'date',
      'date',
      'enum',
      'link',
      'link',
      'list',
      'text',
      'text',
    ])
    expect(columnKind({ type: 'unsupported' })).toBe('text')
    expect(columnKind({ type: 'integer' })).toBe('number')
  })
})

describe('blank values and links', () => {
  it('test_blank_values_include_null_empty_list_and_uncertain_mark', () => {
    for (const value of [null, undefined, '', [], UNCERTAIN]) expect(isBlank(value)).toBe(true)
    for (const value of [0, false, 'x', ['a']]) expect(isBlank(value)).toBe(false)
  })

  it('test_link_targets_strip_brackets_alias_and_heading', () => {
    expect(linkTargets('[[SYS-001]]')).toEqual(['SYS-001'])
    expect(linkTargets(['[[A|alias]]', '[[B#Heading]]'])).toEqual(['A', 'B'])
    expect(linkTargets('Plain name')).toEqual(['Plain name'])
    expect(linkTargets(UNCERTAIN)).toEqual([])
    expect(cellText(['[[A]]', '[[B]]'], 'link')).toBe('A, B')
  })
})

describe('filters', () => {
  it('test_table_number_range_and_enum_filters_combine_with_and', () => {
    const rows: Row[] = [
      { name: 'a', values: { walltime_h: 300, status: 'in_use' } },
      { name: 'b', values: { walltime_h: 450, status: 'retired' } },
      { name: 'c', values: { walltime_h: 800, status: 'retired' } },
      { name: 'd', values: { walltime_h: null, status: 'retired' } },
      { name: 'e', values: { walltime_h: 420, status: 'in_use' } },
    ]
    const filters: { id: string; value: FilterValue }[] = [
      { id: 'walltime_h', value: { kind: 'number', range: [400, 500] } },
      { id: 'status', value: { kind: 'enum', anyOf: ['retired', 'in_use'] } },
    ]
    expect(rows.filter((row) => matchesFilters(row.values, filters)).map((row) => row.name)).toEqual(['b', 'e'])

    const onlyMax: FilterValue = { kind: 'number', range: [null, 450] }
    expect(rows.filter((row) => matchesFilter(row.values.walltime_h, onlyMax)).map((row) => row.name)).toEqual([
      'a',
      'b',
      'e',
    ])
  })

  it('test_filter_kinds_match_typed_values', () => {
    expect(matchesFilter(true, { kind: 'boolean', value: true })).toBe(true)
    expect(matchesFilter(false, { kind: 'boolean', value: true })).toBe(false)
    expect(matchesFilter('2026-10-07T10:00:00', { kind: 'date', range: ['2026-10-07', '2026-10-07'] })).toBe(true)
    expect(matchesFilter('2026-10-08', { kind: 'date', range: [null, '2026-10-07'] })).toBe(false)
    expect(matchesFilter(['[[SYS-001]]', '[[SYS-002]]'], { kind: 'link', target: 'sys-002' })).toBe(true)
    expect(matchesFilter('[[SYS-001]]', { kind: 'link', target: 'SYS-002' })).toBe(false)
    expect(matchesFilter(['md', 'mc'], { kind: 'list', anyOf: ['mc'] })).toBe(true)
    expect(matchesFilter('Solvated in TIP3P', { kind: 'text', contains: 'tip3p' })).toBe(true)
    expect(matchesFilter(UNCERTAIN, { kind: 'text', contains: '?' })).toBe(false)
  })

  it('test_blank_filter_only_and_exclude_treat_uncertain_as_blank', () => {
    const only: FilterValue = { kind: 'blank', only: true }
    const exclude: FilterValue = { kind: 'blank', only: false }
    expect([null, '', [], UNCERTAIN, 'x'].map((value) => matchesFilter(value, only))).toEqual([
      true,
      true,
      true,
      true,
      false,
    ])
    expect([null, UNCERTAIN, 0].map((value) => matchesFilter(value, exclude))).toEqual([false, false, true])
  })

  it('test_empty_filters_carry_no_constraint', () => {
    expect(isEmptyFilter(undefined)).toBe(true)
    expect(isEmptyFilter({ kind: 'number', range: [null, null] })).toBe(true)
    expect(isEmptyFilter({ kind: 'enum', anyOf: [] })).toBe(true)
    expect(isEmptyFilter({ kind: 'text', contains: '' })).toBe(true)
    expect(isEmptyFilter({ kind: 'link', target: '' })).toBe(true)
    expect(isEmptyFilter({ kind: 'date', range: [null, null] })).toBe(true)
    expect(isEmptyFilter({ kind: 'number', range: [1, null] })).toBe(false)
    expect(isEmptyFilter({ kind: 'blank', only: false })).toBe(false)
    expect(isEmptyFilter({ kind: 'boolean', value: false })).toBe(false)
  })

  it('test_to_server_filters_keeps_only_exact_operators', () => {
    const specs = [
      spec('walltime_h', 'number'),
      spec('date', 'date', { type: 'date' }),
      spec('when', 'date', { type: 'datetime' }),
      spec('ok', 'boolean'),
      spec('status', 'enum'),
      spec('tags', 'list'),
      spec('note', 'text'),
      spec('system', 'link'),
      spec('data_path', 'text'),
    ]
    const server = toServerFilters(
      [
        { id: 'walltime_h', value: { kind: 'number', range: [400, null] } },
        { id: 'date', value: { kind: 'date', range: ['2026-01-01', '2026-01-31'] } },
        { id: 'when', value: { kind: 'date', range: ['2026-01-01', null] } },
        { id: 'ok', value: { kind: 'boolean', value: true } },
        { id: 'status', value: { kind: 'enum', anyOf: ['retired'] } },
        { id: 'tags', value: { kind: 'list', anyOf: ['apoe'] } },
        { id: 'note', value: { kind: 'text', contains: 'x' } },
        { id: 'system', value: { kind: 'link', target: 'SYS-001' } },
        { id: 'data_path', value: { kind: 'blank', only: true } },
      ],
      specs,
    )
    expect(server).toEqual([
      { field: 'walltime_h', op: 'ge', value: 400 },
      { field: 'date', op: 'ge', value: '2026-01-01' },
      { field: 'date', op: 'le', value: '2026-01-31' },
      { field: 'ok', op: 'eq', value: true },
      { field: 'status', op: 'eq', value: 'retired' },
      { field: 'tags', op: 'contains', value: 'apoe' },
      { field: 'data_path', op: 'exists', value: false },
    ])
    expect(toServerFilters([{ id: 'status', value: { kind: 'enum', anyOf: ['a', 'b'] } }], specs)).toEqual([])
  })
})

describe('sorting', () => {
  it('test_table_blank_and_uncertain_values_sort_last_both_directions', () => {
    const rows: Row[] = [
      { name: 'blank', values: { rmsd_mean: null } },
      { name: 'high', values: { rmsd_mean: 0.61 } },
      { name: 'uncertain', values: { rmsd_mean: UNCERTAIN } },
      { name: 'low', values: { rmsd_mean: 0.3 } },
      { name: 'missing', values: {} },
      { name: 'empty', values: { rmsd_mean: '' } },
    ]
    const kinds = () => spec('rmsd_mean', 'number')
    const asc = sortRows(rows, [{ id: 'rmsd_mean', desc: false }], valueOf, kinds).map((row) => row.name)
    const desc = sortRows(rows, [{ id: 'rmsd_mean', desc: true }], valueOf, kinds).map((row) => row.name)
    expect(asc.slice(0, 2)).toEqual(['low', 'high'])
    expect(desc.slice(0, 2)).toEqual(['high', 'low'])
    // Blanks keep their input order after the values in both directions.
    expect(asc.slice(2)).toEqual(['blank', 'uncertain', 'missing', 'empty'])
    expect(desc.slice(2)).toEqual(['blank', 'uncertain', 'missing', 'empty'])
  })

  it('test_sort_uses_declared_enum_order_and_false_first_and_multi_keys', () => {
    const rows: Row[] = [
      { name: 'a', values: { status: 'retired', ok: true } },
      { name: 'b', values: { status: 'prepared', ok: false } },
      { name: 'c', values: { status: 'unknown_value', ok: true } },
      { name: 'd', values: { status: 'retired', ok: false } },
    ]
    const specs: Record<string, ColumnSpec> = {
      status: spec('status', 'enum', { enumOrder: ['prepared', 'in_use', 'retired'] }),
      ok: spec('ok', 'boolean'),
    }
    const kindOf = (id: string) => specs[id] ?? spec(id, 'text')
    const byStatus = sortRows(rows, [{ id: 'status', desc: false }], valueOf, kindOf).map((row) => row.name)
    expect(byStatus).toEqual(['b', 'a', 'd', 'c'])
    const byStatusThenOk = sortRows(
      rows,
      [
        { id: 'status', desc: false },
        { id: 'ok', desc: false },
      ],
      valueOf,
      kindOf,
    ).map((row) => row.name)
    expect(byStatusThenOk).toEqual(['b', 'd', 'a', 'c'])
  })
})

describe('profile and column specs', () => {
  const profile = {
    entities: {
      sim_run: {
        status_enum: null,
        status_colors: { raw: '3', processed: '4' },
        fields: [
          { key: 'kind', type: 'enum', values: ['md', { value: 'mc', label: null, file_label: null }] },
          { key: 'status', type: 'enum', values: ['raw', 'processed'] },
          { key: 'rmsd_mean', type: 'number', values: null },
        ],
      },
      system: {
        status_enum: ['prepared', 'in_use', 'retired'],
        status_colors: { retired: '1' },
        fields: [{ key: 'status', type: 'enum', values: null }],
      },
    },
    analysis: {
      entity: 'sim_run',
      selector_field: 'kind',
      state_field: 'status',
      pending_value: 'raw',
      done_value: 'processed',
      quality_field: 'quality',
      data_path_field: 'data_path',
    },
  }

  it('test_column_specs_read_enum_order_status_colors_and_unit', () => {
    const entity = readEntityProfile(profile, 'sim_run')
    const specs = buildColumnSpecs(
      [column('kind', 'enum'), column('status', 'enum'), column('rmsd_mean', 'number', { unit: 'nm' })],
      entity,
    )
    expect(specs.map((s) => [s.key, s.kind, s.enumOrder])).toEqual([
      ['kind', 'enum', ['md', 'mc']],
      ['status', 'enum', ['raw', 'processed']],
      ['rmsd_mean', 'number', null],
    ])
    expect(specs[1]?.statusColors).toEqual({ raw: '3', processed: '4' })
    expect(specs[0]?.statusColors).toBeNull()
    expect(specs[2]?.unit).toBe('nm')

    const system = buildColumnSpecs([column('status', 'enum')], readEntityProfile(profile, 'system'))
    expect(system[0]?.enumOrder).toEqual(['prepared', 'in_use', 'retired'])
    expect(readEntityProfile(profile, 'ppt_import')).toBeNull()
    expect(readEntityProfile(null, 'sim_run')).toBeNull()
  })

  it('test_analysis_block_is_read_from_profile_snapshot', () => {
    expect(readAnalysisBlock(profile)).toEqual({
      entity: 'sim_run',
      stateField: 'status',
      pendingValue: 'raw',
      doneValue: 'processed',
      qualityField: 'quality',
    })
    expect(readAnalysisBlock({ analysis: null })).toBeNull()
    expect(readAnalysisBlock(null)).toBeNull()
    expect(readAnalysisBlock({ analysis: { entity: 'x' } })).toBeNull()
  })

  it('test_analysis_block_without_optional_fields_reads_them_as_null', () => {
    expect(
      readAnalysisBlock({
        analysis: { entity: 'run', state_field: 'status', pending_value: 'raw', quality_field: '' },
      }),
    ).toEqual({ entity: 'run', stateField: 'status', pendingValue: 'raw', doneValue: null, qualityField: null })
  })

  it('test_distinct_values_and_groupable_kinds', () => {
    const rows: Record<string, Json>[] = [
      { status: 'retired', tags: ['b', 'a'] },
      { status: 'new' },
      { status: null, tags: ['a'] },
    ]
    expect(distinctValues(rows, spec('status', 'enum', { enumOrder: ['prepared', 'retired'] }))).toEqual([
      'prepared',
      'retired',
      'new',
    ])
    expect(distinctValues(rows, spec('tags', 'list'))).toEqual(['a', 'b'])
    expect(
      ['enum', 'boolean', 'link', 'text', 'number', 'date', 'list'].map((kind) => isGroupable(kind as never)),
    ).toEqual([true, true, true, true, false, false, false])
  })

  it('test_route_filters_reads_kpi_enum_filters_and_ignores_malformed_state', () => {
    expect(routeFilters({ filters: [{ field: 'status', value: { kind: 'enum', anyOf: ['raw'] } }] })).toEqual([
      { id: 'status', value: { kind: 'enum', anyOf: ['raw'] } },
    ])
    expect(routeFilters(null)).toEqual([])
    expect(routeFilters({ filters: 'status' })).toEqual([])
    expect(
      routeFilters({
        filters: [
          { field: 1, value: { kind: 'enum', anyOf: ['raw'] } },
          { field: 'status', value: { kind: 'enum', anyOf: [1] } },
          { field: 'status', value: { kind: 'text', contains: 'raw' } },
        ],
      }),
    ).toEqual([])
  })
})
