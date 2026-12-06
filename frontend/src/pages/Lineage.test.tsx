import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { canvasDocFixture, lineageGraphFixture } from '@/components/lineage/fixtures'
import { createTestQueryClient, renderRoutes, seedShell, statusFixture } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { Component as LineagePage } from '@/pages/Lineage'
import { envelope, json, mockApi, type Routes } from '@/test/api'

/** The fixture's text card renders Markdown: its `**bold**` becomes <strong>. */
const MARKDOWN_BOLD = { selector: 'strong' }

const GRAPH = 'GET /api/lineage/graph'
const EXPORT = 'POST /api/canvas/export-lineage'
const CANVAS_LIST = {
  items: [{ path: 'Dashboards/board.canvas', name: 'board', mtime: '2026-12-06T10:00:00Z', size: 10, sha256: 'a' }],
}

function renderPage({
  path = '/lineage',
  routes = {},
  noProfile = false,
}: { path?: string; routes?: Routes; noProfile?: boolean } = {}) {
  const api = mockApi({
    [GRAPH]: json(lineageGraphFixture()),
    'GET /api/canvas': json(CANVAS_LIST),
    'GET /api/canvas/file': json(canvasDocFixture()),
    'GET /api/lineage/trace': json({ ...lineageGraphFixture(), root: '', ancestors: [], descendants: [] }),
    'GET /api/notes/lineage-summary': json({
      type: 'device',
      profile_id: 'device-lineage-eln',
      in_active_profile: true,
      parents: [],
      children: [],
      warnings: [],
    }),
    ...routes,
  })
  const client = createTestQueryClient()
  seedShell(client, statusFixture(noProfile ? { active_profile: null } : {}))
  const rendered = renderRoutes(
    [
      { path: '/lineage', Component: LineagePage },
      { path: '/workspace', element: <p>workspace</p> },
    ],
    { client, path },
  )
  return { api, ...rendered }
}

async function graphCard(name: string): Promise<HTMLElement> {
  const text = await screen.findByText(name, { selector: '[data-testid="entity-node"] div' })
  const card = text.closest('[data-testid="entity-node"]')
  if (!(card instanceof HTMLElement)) throw new Error(`no card ${name}`)
  return card
}

beforeAll(() => {
  // React Flow measures edge labels with getBBox, which jsdom lacks.
  Object.defineProperty(SVGElement.prototype, 'getBBox', {
    configurable: true,
    value: () => ({ x: 0, y: 0, width: 0, height: 0 }),
  })
})

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en', theme: 'light' })
})

describe('Lineage page', () => {
  it('test_lineage_page_renders_graph_and_filters_by_type', async () => {
    const { api } = renderPage()
    await graphCard('D2')
    expect(api.calls(GRAPH)[0]?.query.toString()).toBe('')
    const view = screen.getByRole('combobox', { name: 'View' })
    expect(within(view).getByRole('option', { name: 'Dashboards/board.canvas' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Device' }))
    await waitFor(() => expect(api.last(GRAPH)?.query.get('types')).toBe('device'))
  })

  it('test_lineage_page_node_click_traces_and_shows_detail', async () => {
    const { api, router } = renderPage({
      routes: {
        'GET /api/lineage/trace': json({
          ...lineageGraphFixture(),
          root: 'devices/D1.md',
          ancestors: ['stacks/S1.md', 'flakes/F1.md'],
          descendants: [],
        }),
        'GET /api/notes/lineage-summary': json({
          type: 'device',
          profile_id: 'device-lineage-eln',
          in_active_profile: true,
          parents: [],
          children: [],
          warnings: [{ code: 'missing_parent', field: 'stack' }],
        }),
      },
    })
    // fireEvent: user-event's mousedown has no view, which d3-drag (node dragging) reads.
    fireEvent.click(await graphCard('D1'))
    await waitFor(() => expect(api.last('GET /api/lineage/trace')?.query.get('path')).toBe('devices/D1.md'))
    const detail = screen.getByRole('complementary', { name: 'Details' })
    expect(within(detail).getByRole('heading', { name: 'Device 1' })).toBeInTheDocument()
    expect(await within(detail).findByText('A required parent link is empty. (stack)')).toBeInTheDocument()
    await waitFor(async () => expect((await graphCard('D2')).dataset.dimmed).toBe('true'))
    expect((await graphCard('F1')).dataset.dimmed).toBe('false')
    await userEvent.click(within(detail).getByRole('button', { name: 'Open in Workspace' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/workspace'))
    expect(router.state.location.search).toBe('?path=devices%2FD1.md')
  })

  it('test_lineage_page_export_sends_every_position_and_opens_new_canvas', async () => {
    const { api, router } = renderPage({
      routes: {
        [EXPORT]: json(
          {
            path: 'Dashboards/x.canvas',
            sha256: 'b'.repeat(64),
            mtime: '2026-12-06T10:00:00Z',
            changed: true,
            warnings: [],
            nodes: 4,
            edges: 3,
          },
          { status: 201 },
        ),
      },
    })
    await graphCard('D2')
    await userEvent.click(screen.getByRole('button', { name: 'Save as new .canvas' }))
    const dialog = await screen.findByRole('dialog', { name: 'Save the lineage as a new canvas' })
    await userEvent.type(within(dialog).getByLabelText('File path (optional)'), 'Dashboards/x')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save canvas' }))
    await waitFor(() => expect(api.calls(EXPORT)).toHaveLength(1))
    const body = api.last(EXPORT)?.body as {
      path: string
      filter: object
      positions: Record<string, { x: number; y: number; width: number; height: number }>
    }
    expect(body.path).toBe('Dashboards/x.canvas')
    expect(body.filter).toEqual({})
    expect(Object.keys(body.positions).sort()).toEqual(
      ['devices/D1.md', 'devices/D2.md', 'flakes/F1.md', 'stacks/S1.md'].sort(),
    )
    for (const box of Object.values(body.positions)) {
      expect(box.width).toBe(320)
      expect(box.height).toBe(140)
      expect(Number.isInteger(box.x) && Number.isInteger(box.y)).toBe(true)
    }
    expect(body.positions['devices/D1.md']?.x).toBe(body.positions['devices/D2.md']?.x)
    await waitFor(() => expect(router.state.location.search).toBe('?canvas=Dashboards%2Fx.canvas'))
  })

  it('test_lineage_page_export_note_exists_asks_for_another_name', async () => {
    renderPage({ routes: { [EXPORT]: envelope(409, 'note_exists', { details: { path: 'Dashboards/x.canvas' } }) } })
    await graphCard('D2')
    await userEvent.click(screen.getByRole('button', { name: 'Save as new .canvas' }))
    const dialog = await screen.findByRole('dialog', { name: 'Save the lineage as a new canvas' })
    await userEvent.type(within(dialog).getByLabelText('File path (optional)'), 'Dashboards/x')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save canvas' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'A file already exists at Dashboards/x.canvas. Choose another name.',
    )
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('test_lineage_page_truncated_graph_warns_and_disables_export', async () => {
    renderPage({ routes: { [GRAPH]: json({ ...lineageGraphFixture(), truncated: true }) } })
    expect(await screen.findByText('The graph was cut at 2,000 nodes. Narrow the filter.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save as new .canvas' })).toBeDisabled()
  })

  it('test_lineage_page_root_param_filters_and_focus_button_sets_it', async () => {
    const { api, router } = renderPage({ path: '/lineage?root=stacks%2FS1.md' })
    await graphCard('D2')
    expect(api.calls(GRAPH)[0]?.query.get('root')).toBe('stacks/S1.md')
    expect(screen.getByText('Start: S1')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show the whole graph' }))
    await waitFor(() => expect(router.state.location.search).toBe(''))
    await waitFor(() => expect(api.last(GRAPH)?.query.get('root')).toBeNull())
    // fireEvent: user-event's mousedown has no view, which d3-drag (node dragging) reads.
    fireEvent.click(await graphCard('D1'))
    await userEvent.click(screen.getByRole('button', { name: 'Show only this lineage' }))
    await waitFor(() => expect(router.state.location.search).toBe('?root=devices%2FD1.md'))
  })

  it('test_lineage_page_without_profile_shows_guidance_and_still_opens_canvas', async () => {
    const { api, router } = renderPage({ noProfile: true })
    expect(await screen.findByRole('link', { name: 'Choose a profile' })).toHaveAttribute(
      'href',
      '/settings?tab=profiles',
    )
    const view = screen.getByRole('combobox', { name: 'View' })
    await within(view).findByRole('option', { name: 'Dashboards/board.canvas' })
    await userEvent.selectOptions(view, 'Dashboards/board.canvas')
    await waitFor(() => expect(router.state.location.search).toBe('?canvas=Dashboards%2Fboard.canvas'))
    expect(await screen.findByText('bold', MARKDOWN_BOLD)).toBeInTheDocument()
    expect(api.calls(GRAPH)).toHaveLength(0)
  })
})
