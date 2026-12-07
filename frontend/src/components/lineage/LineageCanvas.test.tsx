import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { LineageCanvas, lineageEdges } from '@/components/lineage/LineageCanvas'
import { lineageGraphFixture } from '@/components/lineage/fixtures'
import { initUi } from '@/lib/store'
import { layoutLineage, lineageOf } from '@/lib/lineageLayout'

function renderCanvas(props: Partial<Parameters<typeof LineageCanvas>[0]> = {}) {
  const graph = lineageGraphFixture()
  const positions = layoutLineage(
    graph.nodes.map((node) => ({ id: node.path, column: node.column })),
    graph.edges,
  )
  const onSelect = vi.fn()
  render(
    <div style={{ width: 1000, height: 700 }}>
      <LineageCanvas
        graph={graph}
        positions={positions}
        selected={null}
        highlight={null}
        onSelect={onSelect}
        {...props}
      />
    </div>,
  )
  return { graph, onSelect }
}

function card(name: string): HTMLElement {
  const element = screen.getByText(name).closest('[data-testid="entity-node"]')
  if (!(element instanceof HTMLElement)) throw new Error(`no card for ${name}`)
  return element
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en', theme: 'dark' })
})

describe('LineageCanvas', () => {
  it('test_lineage_nodes_render_name_title_type_label_and_status_badge', async () => {
    renderCanvas()
    await waitFor(() => expect(screen.getByText('SIM-261113-01')).toBeInTheDocument())
    expect(screen.getByText('apoE2–FH in CHARMM36m')).toBeInTheDocument()
    expect(screen.getAllByText('Simulation run')).toHaveLength(2)
    const badges = screen.getAllByTestId('status-badge')
    expect(badges.map((badge) => [badge.textContent, badge.dataset.color])).toEqual([
      ['in_use', '5'],
      ['processed', '4'],
      ['raw', undefined],
    ])
    expect(document.querySelector('.react-flow')?.classList.contains('dark')).toBe(true)
  })

  it('test_lineage_node_click_selects_and_pane_click_clears', async () => {
    const { onSelect } = renderCanvas()
    await waitFor(() => expect(screen.getByText('SIM-261112-01')).toBeInTheDocument())
    fireEvent.click(screen.getByText('SIM-261112-01'))
    expect(onSelect).toHaveBeenLastCalledWith('25_Sim_Runs/SIM-261112-01.md')
    const pane = document.querySelector('.react-flow__pane')
    if (pane === null) throw new Error('no pane')
    fireEvent.click(pane)
    expect(onSelect).toHaveBeenLastCalledWith(null)
  })

  it('test_lineage_nodes_are_draggable_and_selectable_by_default', async () => {
    renderCanvas()
    await waitFor(() => expect(screen.getByText('SIM-261112-01')).toBeInTheDocument())
    const wrapper = document.querySelector('[data-testid="rf__node-25_Sim_Runs/SIM-261112-01.md"]')
    expect(wrapper).toHaveClass('draggable', 'selectable')
  })

  it('test_lineage_read_only_canvas_disables_drag_connect_and_selection', async () => {
    const onNodeMoved = vi.fn()
    const { onSelect } = renderCanvas({ readOnly: true, selected: '25_Sim_Runs/SIM-261112-01.md', onNodeMoved })
    await waitFor(() => expect(screen.getByText('SIM-261112-01')).toBeInTheDocument())
    const wrappers = [...document.querySelectorAll('.react-flow__node')]
    expect(wrappers).toHaveLength(4)
    for (const wrapper of wrappers) {
      expect(wrapper).not.toHaveClass('draggable')
      expect(wrapper).not.toHaveClass('selectable')
    }
    expect(document.querySelectorAll('.react-flow__handle.connectable')).toHaveLength(0)
    fireEvent.click(screen.getByText('SIM-261113-01'))
    const pane = document.querySelector('.react-flow__pane')
    if (pane === null) throw new Error('no pane')
    fireEvent.click(pane)
    expect(onSelect).not.toHaveBeenCalled()
    expect(onNodeMoved).not.toHaveBeenCalled()
    // The given selection is still drawn.
    expect(card('SIM-261112-01').dataset.focused).toBe('true')
  })

  it('test_lineage_highlight_dims_nodes_outside_lineage_and_marks_path_edges', async () => {
    const graph = lineageGraphFixture()
    renderCanvas({
      selected: '25_Sim_Runs/SIM-261112-01.md',
      highlight: lineageOf('25_Sim_Runs/SIM-261112-01.md', graph.edges),
    })
    await waitFor(() => expect(screen.getByText('SIM-261113-01')).toBeInTheDocument())
    expect(card('SIM-261113-01').dataset.dimmed).toBe('true')
    expect(card('SIM-261113-01').className).toContain('opacity-25')
    for (const name of ['SPR-npt298-v1', 'SYS-001', 'SIM-261112-01']) expect(card(name).dataset.dimmed).toBe('false')
    expect(card('SIM-261112-01').dataset.focused).toBe('true')
  })

  it('test_lineage_edges_on_path_get_accent_class_and_others_fade', () => {
    const graph = lineageGraphFixture()
    expect(lineageEdges(graph, null).map((edge) => edge.className)).toEqual([undefined, undefined, undefined])
    const edges = lineageEdges(graph, lineageOf('25_Sim_Runs/SIM-261112-01.md', graph.edges))
    expect(edges.map((edge) => [edge.target, edge.className])).toEqual([
      ['17_Systems/SYS-001.md', 'lineage-edge-on-path'],
      ['25_Sim_Runs/SIM-261112-01.md', 'lineage-edge-on-path'],
      ['25_Sim_Runs/SIM-261113-01.md', 'lineage-edge-off-path'],
    ])
    const dangling = {
      ...graph,
      edges: [...graph.edges, { source: 'gone.md', target: '17_Systems/SYS-001.md', field: 'x' }],
    }
    expect(lineageEdges(dangling, null)).toHaveLength(3)
  })
})
