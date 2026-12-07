import { EditorView } from '@codemirror/view'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { keys } from '@/api/keys'
import type { NoteDoc } from '@/api/types'
import { SYSTEM_TEXT, SHA_A, SHA_B, SHA_C, noteDocFixture, saveResultFixture } from '@/components/editor/fixtures'
import { initialEditorMode, MarkdownEditor, modeShowingPreview } from '@/components/editor/MarkdownEditor'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { envelope, json, mockApi, type Routes } from '@/test/api'

vi.mock('@/components/markdown/MarkdownPreview', () => ({
  MarkdownPreview: ({ source }: { source: string }) => <div data-testid="preview">{source}</div>,
  default: ({ source }: { source: string }) => <div data-testid="preview">{source}</div>,
}))

const PATH = '17_Systems/SYS-002.md'

/** `details` of PUT /api/notes/file's 409 write_conflict (05 1.3). */
function conflictDetails(text: string) {
  return {
    path: PATH,
    expected_sha256: SHA_A,
    actual_sha256: SHA_B,
    actual_mtime: '2026-12-06T09:05:00+09:00',
    current: { sha256: SHA_B, text },
  }
}

async function setup(routes: Routes = {}, doc: NoteDoc = noteDocFixture()) {
  const client = createTestQueryClient()
  seedShell(client)
  const api = mockApi({
    'GET /api/notes/file': json(doc),
    'GET /api/notes/links': json({ outlinks: [], backlinks: [], truncated: false }),
    'GET /api/profiles/:id': json({ id: 'computational-sim', profile: null }),
    ...routes,
  })
  const rendered = renderWithProviders(<MarkdownEditor path={PATH} />, { client, path: `/workspace?path=${PATH}` })
  await waitFor(() => expect(rendered.container.querySelector('.cm-content')).not.toBeNull())
  const view = EditorView.findFromDOM(rendered.container.querySelector('.lsb-code-editor') as HTMLElement)
  if (view === null) throw new Error('no editor view')
  return { ...rendered, api, client, view }
}

function type(view: EditorView, text: string): void {
  act(() => {
    view.dispatch({ changes: { from: view.state.doc.length, insert: text }, userEvent: 'input.type' })
  })
}

function saveButton(): HTMLElement {
  return screen.getByRole('button', { name: 'Save' })
}

describe('MarkdownEditor', () => {
  it('test_mode_showing_preview_turns_edit_into_preview_and_keeps_others', () => {
    expect(initialEditorMode(1279)).toBe('edit')
    expect(initialEditorMode(1280)).toBe('split')
    expect(modeShowingPreview('edit')).toBe('preview')
    expect(modeShowingPreview('split')).toBe('split')
    expect(modeShowingPreview('preview')).toBe('preview')
  })

  it('test_save_sends_if_match_and_uses_returned_sha256_next', async () => {
    const { api, view, client } = await setup({
      'PUT /api/notes/file': json(saveResultFixture({ sha256: SHA_B })),
    })
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    type(view, 'one\n')
    // The note is read again after the save (properties); the server then has the saved version.
    api.set({ 'GET /api/notes/file': json(noteDocFixture({ sha256: SHA_B, text: `${SYSTEM_TEXT}one\n` })) })
    fireEvent.click(saveButton())
    expect(await screen.findByText('Saved')).toBeInTheDocument()
    const first = api.calls('PUT /api/notes/file')[0]
    expect(first?.headers.get('If-Match')).toBe(`"${SHA_A}"`)
    expect(first?.body).toEqual({ text: `${SYSTEM_TEXT}one\n` })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.links(PATH) })

    api.set({ 'PUT /api/notes/file': json(saveResultFixture({ sha256: SHA_C })) })
    type(view, 'two\n')
    fireEvent.click(saveButton())
    await waitFor(() => expect(api.calls('PUT /api/notes/file')).toHaveLength(2))
    expect(api.calls('PUT /api/notes/file')[1]?.headers.get('If-Match')).toBe(`"${SHA_B}"`)
  })

  it('test_save_conflict_opens_dialog_with_disk_diff', async () => {
    const { view } = await setup({
      'PUT /api/notes/file': envelope(409, 'write_conflict', {
        details: {
          path: PATH,
          expected_sha256: SHA_A,
          actual_sha256: SHA_B,
          actual_mtime: null,
          current: { sha256: SHA_B, text: `${SYSTEM_TEXT}disk line\n` },
        },
      }),
    })
    type(view, 'my line\n')
    fireEvent.click(saveButton())
    const dialog = await screen.findByRole('dialog', { name: 'The file changed on disk' })
    expect(within(dialog).getByText('disk line')).toBeInTheDocument()
    expect(within(dialog).getByText('my line')).toBeInTheDocument()
    expect(within(dialog).getByText('disk line').closest('[data-op]')).toHaveAttribute('data-op', 'remove')
    expect(within(dialog).getByText('my line').closest('[data-op]')).toHaveAttribute('data-op', 'add')
    for (const name of ['Load the disk version', 'Merge by hand', 'Overwrite with mine', 'Close']) {
      expect(within(dialog).getAllByRole('button', { name }).length).toBeGreaterThan(0)
    }
  })

  it('test_save_overwrite_resends_with_current_sha256', async () => {
    const conflict = envelope(409, 'write_conflict', {
      details: conflictDetails('disk\n'),
    })
    const { api, view } = await setup({ 'PUT /api/notes/file': conflict })
    type(view, 'mine\n')
    fireEvent.click(saveButton())
    const dialog = await screen.findByRole('dialog', { name: 'The file changed on disk' })
    api.set({ 'PUT /api/notes/file': json(saveResultFixture({ sha256: SHA_C })) })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Overwrite with mine' }))
    // A second confirmation before anything is sent.
    expect(api.calls('PUT /api/notes/file')).toHaveLength(1)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Overwrite' }))
    await waitFor(() => expect(api.calls('PUT /api/notes/file')).toHaveLength(2))
    const resent = api.calls('PUT /api/notes/file')[1]
    expect(resent?.headers.get('If-Match')).toBe(`"${SHA_B}"`)
    expect(resent?.body).toEqual({ text: `${SYSTEM_TEXT}mine\n` })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('test_conflict_load_disk_replaces_buffer_and_merge_keeps_mine_with_disk_beside', async () => {
    const conflict = envelope(409, 'write_conflict', {
      details: conflictDetails('disk text\n'),
    })
    const { api, view } = await setup({ 'PUT /api/notes/file': conflict })
    api.set({ 'GET /api/notes/file': json(noteDocFixture({ sha256: SHA_B, text: 'disk text\n' })) })
    type(view, 'mine\n')
    fireEvent.click(saveButton())
    let dialog = await screen.findByRole('dialog', { name: 'The file changed on disk' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Merge by hand' }))
    expect(view.state.doc.toString()).toBe(`${SYSTEM_TEXT}mine\n`)
    const beside = await screen.findByRole('complementary', { name: 'Comparison' })
    expect(beside).toHaveTextContent('disk text')

    api.set({ 'PUT /api/notes/file': conflict })
    fireEvent.click(saveButton())
    await waitFor(() => expect(api.calls('PUT /api/notes/file')).toHaveLength(2))
    expect(api.calls('PUT /api/notes/file')[1]?.headers.get('If-Match')).toBe(`"${SHA_B}"`)
    dialog = await screen.findByRole('dialog', { name: 'The file changed on disk' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Load the disk version' }))
    await waitFor(() => expect(view.state.doc.toString()).toBe('disk text\n'))
  })

  it('test_conflict_with_removed_file_offers_recreate', async () => {
    const { api, view } = await setup({
      'PUT /api/notes/file': envelope(409, 'write_conflict', {
        details: { path: PATH, actual_sha256: null, current: null },
      }),
      'POST /api/notes': json({ ...saveResultFixture({ sha256: SHA_C }), filled_keys: ['title'] }, { status: 201 }),
    })
    type(view, 'x\n')
    fireEvent.click(saveButton())
    const dialog = await screen.findByRole('dialog', { name: 'The file no longer exists' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create it again at this path' }))
    await waitFor(() => expect(api.calls('POST /api/notes')).toHaveLength(1))
    expect(api.last('POST /api/notes')?.body).toEqual({ path: PATH, text: `${SYSTEM_TEXT}x\n` })
  })

  it('test_external_change_reloads_clean_buffer_and_keeps_dirty_buffer', async () => {
    const { client, view } = await setup()
    // Clean buffer: the refetched note replaces the text.
    act(() => {
      client.setQueryData(keys.noteFile(PATH), noteDocFixture({ sha256: SHA_B, text: `${SYSTEM_TEXT}from disk\n` }))
    })
    await waitFor(() => expect(view.state.doc.toString()).toBe(`${SYSTEM_TEXT}from disk\n`))
    expect(screen.queryByText('The file changed on disk. Your unsaved text is kept.')).toBeNull()

    // Dirty buffer: the text stays and the banner offers the diff.
    type(view, 'mine\n')
    act(() => {
      client.setQueryData(keys.noteFile(PATH), noteDocFixture({ sha256: SHA_C, text: 'other disk text\n' }))
    })
    expect(await screen.findByText('The file changed on disk. Your unsaved text is kept.')).toBeInTheDocument()
    expect(view.state.doc.toString()).toBe(`${SYSTEM_TEXT}from disk\nmine\n`)
    fireEvent.click(screen.getByRole('button', { name: 'Show differences' }))
    const dialog = await screen.findByRole('dialog', { name: 'Changes on disk' })
    expect(within(dialog).getByText('other disk text')).toBeInTheDocument()
  })

  it('test_external_removal_keeps_buffer_and_warns', async () => {
    const { client, api, view } = await setup()
    type(view, 'mine\n')
    api.set({ 'GET /api/notes/file': envelope(404, 'path_not_found') })
    await act(async () => {
      await client.invalidateQueries({ queryKey: keys.noteFile(PATH) })
    })
    expect(await screen.findByText('The file was deleted or moved on disk. Your text is kept.')).toBeInTheDocument()
    expect(view.state.doc.toString()).toBe(`${SYSTEM_TEXT}mine\n`)
  })

  it('test_properties_readonly_while_text_buffer_dirty', async () => {
    const { view } = await setup()
    const status = await screen.findByRole('combobox', { name: 'Status' })
    expect(status).toBeEnabled()
    type(view, 'dirty\n')
    expect(screen.getByRole('combobox', { name: 'Status' })).toBeDisabled()
    expect(screen.getByText('The text has unsaved changes. Save it, then edit properties.')).toBeInTheDocument()
  })

  it('test_save_guardrail_refusal_shows_code_and_rule', async () => {
    const { view } = await setup({
      'PUT /api/notes/file': envelope(403, 'human_area', {
        details: { guardrail: { rule: 'paths.human_only' } },
        requestId: 'req-1',
      }),
    })
    type(view, 'x')
    fireEvent.click(saveButton())
    expect(await screen.findByText('Saving failed: This area is written by people only.')).toBeInTheDocument()
    expect(screen.getByText('Guardrail rule: paths.human_only')).toBeInTheDocument()
    expect(screen.getByText('Request ID: req-1')).toBeInTheDocument()
  })

  it('test_read_only_note_shows_reason_instead_of_editor', async () => {
    const client = createTestQueryClient()
    seedShell(client)
    mockApi({
      'GET /api/notes/file': json(noteDocFixture({ text: null, read_only: 'encoding' })),
      'GET /api/notes/links': json({ outlinks: [], backlinks: [], truncated: false }),
    })
    const { container } = renderWithProviders(<MarkdownEditor path={PATH} />, { client })
    expect(await screen.findByText('This file is not UTF-8 text and cannot be edited here.')).toBeInTheDocument()
    expect(container.querySelector('.cm-content')).toBeNull()
  })

  it('test_missing_note_reports_not_found', async () => {
    const client = createTestQueryClient()
    seedShell(client)
    mockApi({ 'GET /api/notes/file': envelope(404, 'path_not_found') })
    renderWithProviders(<MarkdownEditor path={PATH} />, { client })
    expect(await screen.findByText(`There is no note at ${PATH}.`)).toBeInTheDocument()
  })

  it('test_generated_note_banner_opens_pending_diff', async () => {
    const doc = noteDocFixture({ generated: { generated_by: 'ppt_import', edited: true, pending_id: 'p1' } })
    await setup(
      {
        'GET /api/pending/:id': json({
          id: 'p1',
          path: PATH,
          reason: 'body_edited',
          created_at: '2026-12-06T09:00:00+09:00',
          origin_detail: 'worker:ppt_import',
          action: 'overwrite',
          dismissed: false,
          current: { sha256: SHA_A, text: 'old line\n' },
          proposed: { sha256: SHA_B, text: 'new line\n' },
        }),
        'GET /api/notifications': json({ items: [] }),
      },
      doc,
    )
    expect(screen.getByText(/Generated by ppt_import/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'View the pending new version' }))
    const dialog = await screen.findByRole('dialog', { name: 'Pending generated version' })
    expect(await within(dialog).findByText('new line')).toBeInTheDocument()
  })
})
