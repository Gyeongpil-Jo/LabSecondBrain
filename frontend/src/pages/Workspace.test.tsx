import { EditorView } from '@codemirror/view'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { TreeFile } from '@/api/types'
import { SYSTEM_TEXT, noteDocFixture } from '@/components/editor/fixtures'
import type { MarkdownPreviewProps } from '@/components/markdown/MarkdownPreview'
import { createTestQueryClient, renderRoutes, seedShell } from '@/components/shell/testing'
import { Component as Workspace } from '@/pages/Workspace'
import { getUi, setUi } from '@/lib/store'
import { openNote } from '@/nav'
import { json, mockApi } from '@/test/api'

vi.mock('@/components/markdown/MarkdownPreview', () => {
  const FakePreview = ({ source, scrollTarget }: Pick<MarkdownPreviewProps, 'source' | 'scrollTarget'>) => (
    <div data-testid="preview" data-scroll-heading={scrollTarget?.heading} data-scroll-key={scrollTarget?.key}>
      {source}
    </div>
  )
  return { MarkdownPreview: FakePreview, default: FakePreview }
})

const NOTE = '17_Systems/SYS-002.md'
const OTHER = 'Readme.md'

function treeFile(path: string): TreeFile {
  const base = path.slice(path.lastIndexOf('/') + 1, path.lastIndexOf('.'))
  return {
    path,
    name: base,
    ext: 'md',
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
    'GET /api/notes/tree': json({
      folders: ['17_Systems'],
      items: [treeFile(NOTE), treeFile(OTHER)],
      truncated: false,
    }),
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
    'GET /api/profiles/:id': json({ id: 'computational-sim', profile: null }),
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
    const { api } = setup('/workspace?q=gyration')
    expect(await screen.findByRole('searchbox', { name: 'Search text' })).toHaveValue('gyration')
    await waitFor(() => expect(api.last('GET /api/search')?.query.get('q')).toBe('gyration'))
  })

  it('test_workspace_link_heading_opens_preview_scrolled_to_heading', async () => {
    const { router } = setup('/workspace')
    await screen.findByText('No note is open')
    act(() => openNote(OTHER, 'Readme'))
    // jsdom is narrower than the split width, so the editor would start in edit mode; a heading opens the preview.
    const preview = await screen.findByTestId('preview')
    expect(preview).toHaveAttribute('data-scroll-heading', 'Readme')
    const firstKey = preview.dataset.scrollKey
    expect(firstKey).toBe(router.state.location.key)

    // The same note again (another [[Readme#Readme]] click) is a new request with a new key.
    act(() => openNote(OTHER, 'Readme'))
    await waitFor(() => expect(screen.getByTestId('preview').dataset.scrollKey).not.toBe(firstKey))
    expect(screen.getByTestId('preview')).toHaveAttribute('data-scroll-heading', 'Readme')
  })

  it('test_workspace_without_heading_keeps_edit_mode_and_no_scroll_target', async () => {
    setup(`/workspace?path=${encodeURIComponent(OTHER)}`)
    expect(await screen.findByRole('button', { name: 'Edit' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByTestId('preview')).toBeNull()
  })

  it('test_workspace_dirty_note_asks_before_switching', async () => {
    const { container, router } = setup(`/workspace?path=${encodeURIComponent(NOTE)}`)
    const view = await editorView(container)
    await waitFor(() => expect(view.state.doc.toString()).toBe(SYSTEM_TEXT))
    act(() => {
      view.dispatch({ changes: { from: view.state.doc.length, insert: 'draft\n' } })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Readme' }))
    const dialog = await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Stay' }))
    expect(router.state.location.search).toBe(`?path=${encodeURIComponent(NOTE)}`)
    expect(view.state.doc.toString()).toBe(`${SYSTEM_TEXT}draft\n`)

    fireEvent.click(screen.getByRole('button', { name: 'Readme' }))
    fireEvent.click(
      within(await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })).getByRole('button', {
        name: 'Discard and leave',
      }),
    )
    await waitFor(() => expect(router.state.location.search).toBe('?path=Readme.md'))
  })
})
