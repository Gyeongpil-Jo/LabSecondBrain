import {
  DAGRE_NODE_LIMIT,
  LINEAGE_NODE_HEIGHT,
  LINEAGE_NODE_WIDTH,
  layoutByColumn,
  layoutLineage,
  lineageFromSets,
  lineageOf,
  usesSimpleLayout,
} from '@/lib/lineageLayout'

const chain = [
  { id: 'protocol/P1.md', column: 0 },
  { id: 'system/SYS-1.md', column: 1 },
  { id: 'system/SYS-2.md', column: 1 },
  { id: 'system/SYS-3.md', column: 1 },
  { id: 'input/INP-1.md', column: 3 },
  { id: 'input/INP-2.md', column: 3 },
  { id: 'run/R1.md', column: 4 },
]
const chainEdges = [
  { source: 'protocol/P1.md', target: 'system/SYS-1.md' },
  { source: 'protocol/P1.md', target: 'system/SYS-2.md' },
  { source: 'system/SYS-1.md', target: 'input/INP-1.md' },
  { source: 'system/SYS-3.md', target: 'input/INP-2.md' },
  { source: 'input/INP-1.md', target: 'run/R1.md' },
]

describe('layoutLineage', () => {
  it('test_layout_same_column_nodes_share_x', () => {
    const positions = layoutLineage(chain, chainEdges)
    const xOf = (id: string): number => positions[id]?.x ?? Number.NaN
    expect(Object.keys(positions).sort()).toEqual(chain.map((node) => node.id).sort())
    expect(xOf('system/SYS-1.md')).toBe(xOf('system/SYS-2.md'))
    expect(xOf('system/SYS-2.md')).toBe(xOf('system/SYS-3.md'))
    expect(xOf('input/INP-1.md')).toBe(xOf('input/INP-2.md'))
    // Columns keep their order even across the empty column 2.
    expect(xOf('protocol/P1.md')).toBeLessThan(xOf('system/SYS-1.md'))
    expect(xOf('system/SYS-1.md')).toBeLessThan(xOf('input/INP-1.md'))
    expect(xOf('input/INP-1.md')).toBeLessThan(xOf('run/R1.md'))
  })

  it('test_layout_positions_are_top_left_and_boxes_do_not_overlap', () => {
    const positions = layoutLineage(chain, chainEdges)
    const systems = ['system/SYS-1.md', 'system/SYS-2.md', 'system/SYS-3.md'].map(
      (id) => positions[id]?.y ?? Number.NaN,
    )
    systems.sort((a, b) => a - b)
    for (let i = 1; i < systems.length; i += 1) {
      expect((systems[i] ?? 0) - (systems[i - 1] ?? 0)).toBeGreaterThanOrEqual(LINEAGE_NODE_HEIGHT)
    }
    const gap = (positions['system/SYS-1.md']?.x ?? 0) - (positions['protocol/P1.md']?.x ?? 0)
    expect(gap).toBeGreaterThanOrEqual(LINEAGE_NODE_WIDTH)
  })

  it('test_layout_backward_edge_is_left_out_of_layout_and_does_not_throw', () => {
    const positions = layoutLineage(
      [
        { id: 'a', column: 0 },
        { id: 'b', column: 1 },
      ],
      [
        { source: 'a', target: 'b' },
        { source: 'b', target: 'a' },
        { source: 'a', target: 'ghost' },
      ],
    )
    expect(positions.a?.x).toBeLessThan(positions.b?.x ?? Number.NaN)
  })

  it('test_layout_above_node_limit_uses_simple_column_layout', () => {
    const many = Array.from({ length: DAGRE_NODE_LIMIT + 1 }, (_, i) => ({
      id: `n${String(i).padStart(4, '0')}`,
      column: i % 3,
    }))
    expect(usesSimpleLayout(many.length)).toBe(true)
    expect(usesSimpleLayout(DAGRE_NODE_LIMIT)).toBe(false)
    expect(layoutLineage(many, [])).toEqual(layoutByColumn(many))
  })
})

describe('layoutByColumn', () => {
  it('test_layout_by_column_places_by_column_and_name_order', () => {
    const positions = layoutByColumn([
      { id: 'x/b.md', column: 1, name: 'B-2' },
      { id: 'x/a.md', column: 1, name: 'a-1' },
      { id: 'x/p.md', column: 0, name: 'P' },
    ])
    expect(positions).toEqual({
      'x/p.md': { x: 0, y: 0 },
      'x/a.md': { x: 440, y: 0 },
      'x/b.md': { x: 440, y: 180 },
    })
  })
})

describe('lineageOf', () => {
  it('test_lineage_of_cyclic_edges_terminates', () => {
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'c' },
      { source: 'c', target: 'a' },
      { source: 'c', target: 'd' },
    ]
    const lineage = lineageOf('b', edges)
    expect([...lineage.ancestors].sort()).toEqual(['a', 'c'])
    expect([...lineage.descendants].sort()).toEqual(['a', 'c', 'd'])
    expect([...lineage.nodes].sort()).toEqual(['a', 'b', 'c', 'd'])
  })

  it('test_lineage_of_keeps_sibling_branches_off_the_path', () => {
    const lineage = lineageOf('system/SYS-1.md', chainEdges)
    expect([...lineage.nodes].sort()).toEqual(['input/INP-1.md', 'protocol/P1.md', 'run/R1.md', 'system/SYS-1.md'])
    expect(lineage.hasEdge({ source: 'protocol/P1.md', target: 'system/SYS-1.md' })).toBe(true)
    expect(lineage.hasEdge({ source: 'protocol/P1.md', target: 'system/SYS-2.md' })).toBe(false)
    expect(lineage.hasEdge({ source: 'input/INP-1.md', target: 'run/R1.md' })).toBe(true)
  })

  it('test_lineage_from_sets_uses_server_ancestors_and_descendants', () => {
    const lineage = lineageFromSets('b', ['a'], ['z'])
    expect([...lineage.nodes].sort()).toEqual(['a', 'b', 'z'])
    expect(lineage.hasEdge({ source: 'a', target: 'b' })).toBe(true)
    expect(lineage.hasEdge({ source: 'a', target: 'z' })).toBe(false)
  })
})
