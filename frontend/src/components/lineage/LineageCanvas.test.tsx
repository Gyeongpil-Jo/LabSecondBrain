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
    await waitFor(() => expect(screen.getByText('D2')).toBeInTheDocument())
    expect(screen.getByText('Stack one')).toBeInTheDocument()
    expect(screen.getAllByText('Device')).toHaveLength(2)
    const badges = screen.getAllByTestId('status-badge')
    expect(badges.map((badge) => [badge.textContent, badge.dataset.color])).toEqual([
      ['bonded', '5'],
      ['measured', '4'],
      ['dead', undefined],
    ])
    expect(document.querySelector('.react-flow')?.classList.contains('dark')).toBe(true)
  })

  it('test_lineage_node_click_selects_and_pane_click_clears', async () => {
    const { onSelect } = renderCanvas()
    await waitFor(() => expect(screen.getByText('D1')).toBeInTheDocument())
    fireEvent.click(screen.getByText('D1'))
    expect(onSelect).toHaveBeenLastCalledWith('devices/D1.md')
    const pane = document.querySelector('.react-flow__pane')
    if (pane === null) throw new Error('no pane')
    fireEvent.click(pane)
    expect(onSelect).toHaveBeenLastCalledWith(null)
  })

  it('test_lineage_nodes_are_draggable_and_selectable_by_default', async () => {
    renderCanvas()
    await waitFor(() => expect(screen.getByText('D1')).toBeInTheDocument())
    const wrapper = document.querySelector('[data-testid="rf__node-devices/D1.md"]')
    expect(wrapper).toHaveClass('draggable', 'selectable')
  })

  it('test_lineage_read_only_canvas_disables_drag_connect_and_selection', async () => {
    const onNodeMoved = vi.fn()
    const { onSelect } = renderCanvas({ readOnly: true, selected: 'devices/D1.md', onNodeMoved })
    await waitFor(() => expect(screen.getByText('D1')).toBeInTheDocument())
    const wrappers = [...document.querySelectorAll('.react-flow__node')]
    expect(wrappers).toHaveLength(4)
    for (const wrapper of wrappers) {
      expect(wrapper).not.toHaveClass('draggable')
      expect(wrapper).not.toHaveClass('selectable')
    }
    expect(document.querySelectorAll('.react-flow__handle.connectable')).toHaveLength(0)
    fireEvent.click(screen.getByText('D2'))
    const pane = document.querySelector('.react-flow__pane')
    if (pane === null) throw new Error('no pane')
    fireEvent.click(pane)
    expect(onSelect).not.toHaveBeenCalled()
    expect(onNodeMoved).not.toHaveBeenCalled()
    // The given selection is still drawn.
    expect(card('D1').dataset.focused).toBe('true')
  })

  it('test_lineage_highlight_dims_nodes_outside_lineage_and_marks_path_edges', async () => {
    const graph = lineageGraphFixture()
    renderCanvas({ selected: 'devices/D1.md', highlight: lineageOf('devices/D1.md', graph.edges) })
    await waitFor(() => expect(screen.getByText('D2')).toBeInTheDocument())
    expect(card('D2').dataset.dimmed).toBe('true')
    expect(card('D2').className).toContain('opacity-25')
    for (const name of ['F1', 'S1', 'D1']) expect(card(name).dataset.dimmed).toBe('false')
    expect(card('D1').dataset.focused).toBe('true')
  })

  it('test_lineage_edges_on_path_get_accent_class_and_others_fade', () => {
    const graph = lineageGraphFixture()
    expect(lineageEdges(graph, null).map((edge) => edge.className)).toEqual([undefined, undefined, undefined])
    const edges = lineageEdges(graph, lineageOf('devices/D1.md', graph.edges))
    expect(edges.map((edge) => [edge.target, edge.className])).toEqual([
      ['stacks/S1.md', 'lineage-edge-on-path'],
      ['devices/D1.md', 'lineage-edge-on-path'],
      ['devices/D2.md', 'lineage-edge-off-path'],
    ])
    const dangling = { ...graph, edges: [...graph.edges, { source: 'gone.md', target: 'stacks/S1.md', field: 'x' }] }
    expect(lineageEdges(dangling, null)).toHaveLength(3)
  })
})
