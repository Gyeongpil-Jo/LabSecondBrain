import { EditorView } from '@codemirror/view'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { TreeFile } from '@/api/types'
import { DEVICE_TEXT, noteDocFixture } from '@/components/editor/fixtures'
import { createTestQueryClient, renderRoutes, seedShell } from '@/components/shell/testing'
import { Component as Workspace } from '@/pages/Workspace'
import { getUi, setUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

vi.mock('@/components/markdown/MarkdownPreview', () => ({
  MarkdownPreview: ({ source }: { source: string }) => <div data-testid="preview">{source}</div>,
  default: ({ source }: { source: string }) => <div data-testid="preview">{source}</div>,
}))

beforeAll(() => {
  Range.prototype.getClientRects ??= () => [] as unknown as DOMRectList
  Range.prototype.getBoundingClientRect ??= () => new DOMRect()
})

const NOTE = 'Devices/G-JJ-003.md'
const OTHER = 'Readme.md'

function treeFile(path: string): TreeFile {
  const base = path.slice(path.lastIndexOf('/') + 1, path.lastIndexOf('.'))
  return {
    path,
    name: base,
    ext: '.md',
    type: null,
    title: base,
    mtime: '2026-12-06T09:00:00+09:00',
    size: 1,
    generated_by: null,
    fm_state: 'ok',
  }
}

function setup(path: string) {
  setUi({ modal: null })
  const client = createTestQueryClient()
  seedShell(client)
  const api = mockApi({
    'GET /api/notes/tree': json({ folders: ['Devices'], items: [treeFile(NOTE), treeFile(OTHER)], truncated: false }),
    'GET /api/notes/file': (request) =>
      json(
        request.query.get('path') === OTHER
          ? noteDocFixture({ path: OTHER, name: 'Readme', text: '# Readme\n', properties: [], entity: null })
          : noteDocFixture(),
      ),
    'GET /api/notes/links': json({ outlinks: [], backlinks: [], truncated: false }),
    'GET /api/notes/related-slides': json({ items: [] }),
    'GET /api/notes/lineage-summary': json({
      type: null,
      profile_id: null,
      in_active_profile: true,
      parents: [],
      children: [],
      warnings: [],
    }),
    'GET /api/profiles/:id': json({ id: 'device-lineage-eln', profile: null }),
    'GET /api/search': json({ items: [], total: 0, limit: 50, offset: 0 }),
  })
  const rendered = renderRoutes(
    [
      { path: '/workspace', Component: Workspace },
      { path: '/lineage', element: <p>lineage</p> },
    ],
    { client, path },
  )
  return { ...rendered, api }
}

async function editorView(container: HTMLElement): Promise<EditorView> {
  await waitFor(() => expect(container.querySelector('.cm-content')).not.toBeNull())
  const view = EditorView.findFromDOM(container.querySelector('.lsb-code-editor') as HTMLElement)
  if (view === null) throw new Error('no editor view')
  return view
}

describe('Workspace', () => {
  it('test_workspace_without_path_shows_empty_state_and_capture_actions', async () => {
    setup('/workspace')
    expect(await screen.findByText('No note is open')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'New note (Quick Capture)' }))
    expect(getUi().modal).toEqual({ kind: 'quickCapture' })
  })

  it('test_workspace_opens_note_from_tree_with_link_panel', async () => {
    const { container, router } = setup('/workspace')
    fireEvent.click(await screen.findByRole('button', { name: 'Readme' }))
    await waitFor(() => expect(router.state.location.search).toBe('?path=Readme.md'))
    const view = await editorView(container)
    await waitFor(() => expect(view.state.doc.toString()).toBe('# Readme\n'))
    expect(screen.getByRole('complementary', { name: 'Links of the note' })).toBeInTheDocument()
  })

  it('test_workspace_q_param_opens_search_tab', async () => {
    const { api } = setup('/workspace?q=junction')
    expect(await screen.findByRole('searchbox', { name: 'Search text' })).toHaveValue('junction')
    await waitFor(() => expect(api.last('GET /api/search')?.query.get('q')).toBe('junction'))
  })

  it('test_workspace_dirty_note_asks_before_switching', async () => {
    const { container, router } = setup(`/workspace?path=${encodeURIComponent(NOTE)}`)
    const view = await editorView(container)
    await waitFor(() => expect(view.state.doc.toString()).toBe(DEVICE_TEXT))
    act(() => {
      view.dispatch({ changes: { from: view.state.doc.length, insert: 'draft\n' } })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Readme' }))
    const dialog = await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Stay' }))
    expect(router.state.location.search).toBe(`?path=${encodeURIComponent(NOTE)}`)
    expect(view.state.doc.toString()).toBe(`${DEVICE_TEXT}draft\n`)

    fireEvent.click(screen.getByRole('button', { name: 'Readme' }))
    fireEvent.click(
      within(await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })).getByRole('button', {
        name: 'Discard and leave',
      }),
    )
    await waitFor(() => expect(router.state.location.search).toBe('?path=Readme.md'))
  })
})
