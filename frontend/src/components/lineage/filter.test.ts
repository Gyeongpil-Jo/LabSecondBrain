import {
  EMPTY_FILTER_INPUTS,
  exportPath,
  exportPositions,
  filterKey,
  toLineageFilter,
} from '@/components/lineage/filter'

describe('lineage filter', () => {
  it('test_filter_empty_inputs_send_no_parameters', () => {
    expect(toLineageFilter(EMPTY_FILTER_INPUTS, null)).toEqual({})
    expect(filterKey(toLineageFilter(EMPTY_FILTER_INPUTS, null))).toBe('{}')
  })

  it('test_filter_inputs_become_lineage_filter_fields', () => {
    const filter = toLineageFilter(
      {
        types: ['system', 'sim_run'],
        statuses: ' raw, ,processed ',
        q: '  apoE ',
        direction: 'ancestors',
        depth: 3,
        includePpt: false,
      },
      '25_Sim_Runs/SIM-261112-01.md',
    )
    expect(filter).toEqual({
      types: ['system', 'sim_run'],
      statuses: ['raw', 'processed'],
      q: 'apoE',
      root: '25_Sim_Runs/SIM-261112-01.md',
      direction: 'ancestors',
      depth: 3,
      include_ppt: false,
    })
  })

  it('test_filter_direction_and_depth_need_a_root_and_depth_is_clamped', () => {
    const inputs = { ...EMPTY_FILTER_INPUTS, direction: 'descendants' as const, depth: 4 }
    expect(toLineageFilter(inputs, null)).toEqual({})
    expect(toLineageFilter({ ...inputs, depth: 42 }, 'a.md')).toEqual({ root: 'a.md', direction: 'descendants' })
    expect(toLineageFilter({ ...inputs, depth: 0 }, 'a.md')).toEqual({
      root: 'a.md',
      direction: 'descendants',
      depth: 1,
    })
  })

  it('test_export_path_adds_extension_and_empty_means_server_default', () => {
    expect(exportPath('  ')).toBeUndefined()
    expect(exportPath('Dashboards/My board')).toBe('Dashboards/My board.canvas')
    expect(exportPath('a.CANVAS')).toBe('a.CANVAS')
  })

  it('test_export_positions_cover_every_node_as_integer_boxes', () => {
    expect(exportPositions({ 'a.md': { x: 10.6, y: -0.4 } }, ['a.md', 'b.md'])).toEqual({
      'a.md': { x: 11, y: 0, width: 320, height: 140 },
      'b.md': { x: 0, y: 0, width: 320, height: 140 },
    })
    expect(Object.is(exportPositions({ a: { x: -0.4, y: 0 } }, ['a']).a?.x, 0)).toBe(true)
  })
})
