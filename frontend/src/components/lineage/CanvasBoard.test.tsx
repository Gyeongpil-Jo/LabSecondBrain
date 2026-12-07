import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { CanvasDoc, CanvasViolation } from '@/api/types'
import { CanvasBoard } from '@/components/lineage/CanvasBoard'
import { CANVAS_SHA, CANVAS_SHA_2, canvasDocFixture } from '@/components/lineage/fixtures'
import { usePaletteCommands } from '@/components/shell/CommandPalette'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { envelope, json, mockApi, type MockApi } from '@/test/api'

/** The palette's `note.save` command as the palette builds it (06 2.7), as a plain button. */
function PaletteSaveButton() {
  const command = usePaletteCommands('').find((candidate) => candidate.id === 'note.save')
  return (
    <button
      type="button"
      disabled={command?.disabledReason !== undefined}
      title={command?.disabledReason}
      onClick={() => command?.run()}
    >
      palette save
    </button>
  )
}

/** The fixture's text card renders Markdown: its `**bold**` becomes <strong>. */
const MARKDOWN_BOLD = { selector: 'strong' }

const PATH = 'Dashboards/board.canvas'
const SAVE_ROUTE = 'PUT /api/canvas/file'

function savedResult(sha256 = CANVAS_SHA_2) {
  return { path: PATH, sha256, mtime: '2026-12-06T11:00:00+09:00', changed: true, warnings: [] }
}

/** `details` of the canvas route's 409 write_conflict (05 1.3): the disk file as parsed JSON. */
function conflictDetails(document: Record<string, unknown>) {
  return {
    path: PATH,
    expected_sha256: CANVAS_SHA,
    actual_sha256: CANVAS_SHA_2,
    actual_mtime: '2026-12-06T11:00:00+09:00',
    current: { sha256: CANVAS_SHA_2, document },
  }
}

function renderBoard(
  doc: CanvasDoc = canvasDocFixture(),
  routes: Parameters<typeof mockApi>[0] = {},
  readOnly = false,
  withPalette = false,
) {
  const api = mockApi({
    'GET /api/canvas/file': json(doc),
    'GET /api/templates': json({ profile_id: 'computational-sim', entities: [], quick_actions: [] }),
    ...routes,
  })
  const client = createTestQueryClient()
  seedShell(client, statusFixture(readOnly ? { vault: 'read_only' } : {}))
  const rendered = renderWithProviders(
    <div style={{ width: 1200, height: 800 }}>
      {withPalette && <PaletteSaveButton />}
      <CanvasBoard path={PATH} />
    </div>,
    { client },
  )
  return { api, ...rendered }
}

function lastBody(api: MockApi): { document: Record<string, unknown> } {
  return api.last(SAVE_ROUTE)?.body as { document: Record<string, unknown> }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en', theme: 'light' })
})

describe('CanvasBoard', () => {
  it('test_canvas_board_renders_cards_by_kind', async () => {
    renderBoard()
    expect(await screen.findByText('bold', MARKDOWN_BOLD)).toBeInTheDocument()
    expect(screen.getByText('NPT 298 K protocol')).toBeInTheDocument()
    expect(screen.getByText('sim_protocol')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: '_attachments/plot.png' })).toHaveAttribute(
      'src',
      '/api/attachments/file?path=_attachments%2Fplot.png',
    )
    expect(screen.getByText('File not found: gone.md')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open in new tab' })).toHaveAttribute('href', 'https://example.org/paper')
    expect(screen.getByRole('link', { name: 'Open in new tab' })).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByText('Unknown card type: portal')).toBeInTheDocument()
    expect(screen.getByText('Systems')).toBeInTheDocument()
    expect(screen.getAllByTestId('canvas-node-file')).toHaveLength(3)
  })

  it('test_canvas_board_save_without_edits_sends_document_unchanged_with_if_match', async () => {
    const doc = canvasDocFixture()
    const { api } = renderBoard(doc, { [SAVE_ROUTE]: json(savedResult(CANVAS_SHA)) })
    await screen.findByText('bold', MARKDOWN_BOLD)
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.calls(SAVE_ROUTE)).toHaveLength(1))
    const request = api.last(SAVE_ROUTE)
    expect(request?.query.get('path')).toBe(PATH)
    expect(request?.headers.get('If-Match')).toBe(`"${CANVAS_SHA}"`)
    expect(lastBody(api).document).toStrictEqual(doc.document)
    expect(JSON.stringify(lastBody(api).document)).toBe(JSON.stringify(doc.document))
  })

  it('test_canvas_board_added_text_card_is_saved_with_integer_geometry', async () => {
    const { api } = renderBoard(canvasDocFixture(), { [SAVE_ROUTE]: json(savedResult()) })
    await screen.findByText('bold', MARKDOWN_BOLD)
    await userEvent.click(screen.getByRole('button', { name: 'Add text' }))
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.calls(SAVE_ROUTE)).toHaveLength(1))
    const nodes = lastBody(api).document.nodes as Record<string, unknown>[]
    expect(nodes).toHaveLength(8)
    const added = nodes[7] ?? {}
    expect(Object.keys(added)).toEqual(['id', 'type', 'text', 'x', 'y', 'width', 'height'])
    expect(added.id).toMatch(/^[0-9a-f]{16}$/)
    expect(Number.isInteger(added.x) && Number.isInteger(added.y)).toBe(true)
    // The other cards are sent as read.
    expect(nodes.slice(0, 7)).toStrictEqual(canvasDocFixture().document.nodes)
    await waitFor(() => expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument())
  })

  it('test_canvas_board_conflict_shows_counts_and_overwrite_resends_with_current_sha', async () => {
    const disk = structuredClone(canvasDocFixture().document) as { nodes: Record<string, unknown>[] }
    disk.nodes = disk.nodes.filter((node) => node.id !== 'u1')
    disk.nodes.push({ id: 'theirs', type: 'text', text: 'x', x: 0, y: 0, width: 10, height: 10 })
    const first = disk.nodes[1]
    if (first !== undefined) first.text = 'changed on disk'
    let calls = 0
    const { api } = renderBoard(canvasDocFixture(), {
      [SAVE_ROUTE]: () => {
        calls += 1
        return calls === 1
          ? envelope(409, 'write_conflict', { details: conflictDetails(disk) })
          : json(savedResult('c'.repeat(64)))
      },
    })
    await screen.findByText('bold', MARKDOWN_BOLD)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const dialog = await screen.findByRole('dialog', { name: 'The canvas changed on disk' })
    expect(within(dialog).getByTestId('conflict-nodes')).toHaveTextContent('Cards: 1 added, 1 removed, 1 changed')
    expect(within(dialog).getByTestId('conflict-edges')).toHaveTextContent('Edges: 0 added, 0 removed, 0 changed')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Overwrite with mine' }))
    await waitFor(() => expect(api.calls(SAVE_ROUTE)).toHaveLength(2))
    expect(api.last(SAVE_ROUTE)?.headers.get('If-Match')).toBe(`"${CANVAS_SHA_2}"`)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('test_canvas_board_conflict_load_disk_version_replaces_board', async () => {
    const disk = { nodes: [{ id: 'only', type: 'text', text: 'disk text', x: 0, y: 0, width: 100, height: 60 }] }
    const { api } = renderBoard(canvasDocFixture(), {
      [SAVE_ROUTE]: envelope(409, 'write_conflict', { details: conflictDetails(disk) }),
    })
    await screen.findByText('bold', MARKDOWN_BOLD)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const dialog = await screen.findByRole('dialog', { name: 'The canvas changed on disk' })
    api.set({ 'GET /api/canvas/file': json(canvasDocFixture({ sha256: CANVAS_SHA_2, document: disk })) })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Load disk version' }))
    expect(await screen.findByText('disk text')).toBeInTheDocument()
    expect(screen.queryByText('bold', MARKDOWN_BOLD)).not.toBeInTheDocument()
  })

  it('test_canvas_board_invalid_save_lists_violations_and_selects_element', async () => {
    const violation = {
      code: 'non_positive_size',
      scope: 'node',
      element_id: 't1',
      key: 'width',
      value: '0',
      message: 'width must be positive',
    }
    renderBoard(canvasDocFixture(), {
      [SAVE_ROUTE]: envelope(422, 'canvas_invalid', { details: { violations: [violation] } }),
    })
    await screen.findByText('bold', MARKDOWN_BOLD)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const list = await screen.findByRole('list', { name: 'The canvas was not saved. Problems: 1' })
    const item = within(list).getByRole('button', { name: 'Card t1: Width or height is not positive.' })
    await userEvent.click(item)
    const node = screen.getByText('bold', MARKDOWN_BOLD).closest('.react-flow__node')
    await waitFor(() => expect(node?.classList.contains('selected')).toBe(true))
  })

  it('test_canvas_board_read_warnings_listed_without_blocking_save', async () => {
    const warning: CanvasViolation = {
      code: 'schema',
      scope: 'node',
      element_id: 'u1',
      key: 'type:enum',
      value: '"portal"',
      message: 'unknown type',
    }
    const { api } = renderBoard(canvasDocFixture({ warnings: [warning] }), { [SAVE_ROUTE]: json(savedResult()) })
    expect(await screen.findByText('Problems already in this file: 1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Card u1: Not valid JSON Canvas: type:enum' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.calls(SAVE_ROUTE)).toHaveLength(1))
  })

  it('test_canvas_board_unreadable_file_shows_error_and_path_only', async () => {
    mockApi({ 'GET /api/canvas/file': envelope(422, 'canvas_unreadable', { details: { reason: 'duplicate_key' } }) })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<CanvasBoard path={PATH} />, { client })
    expect(await screen.findByRole('alert')).toHaveTextContent('The canvas file cannot be read.')
    expect(screen.getByText(PATH)).toBeInTheDocument()
    expect(screen.queryByRole('toolbar')).not.toBeInTheDocument()
  })

  it('test_canvas_board_read_only_vault_disables_save_and_tools', async () => {
    renderBoard(canvasDocFixture(), {}, true)
    await screen.findByText('bold', MARKDOWN_BOLD)
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add text' })).toBeDisabled()
  })

  it('test_canvas_board_palette_save_saves_open_canvas_only_when_dirty', async () => {
    const { api } = renderBoard(canvasDocFixture(), { [SAVE_ROUTE]: json(savedResult()) }, false, true)
    await screen.findByText('bold', MARKDOWN_BOLD)
    // 06 2.7: like the note editor, the palette's save needs changes.
    const paletteSave = screen.getByRole('button', { name: 'palette save' })
    expect(paletteSave).toBeDisabled()
    expect(paletteSave).toHaveAttribute('title', 'Nothing to save.')
    await userEvent.click(screen.getByRole('button', { name: 'Add text' }))
    await waitFor(() => expect(paletteSave).toBeEnabled())
    await userEvent.click(paletteSave)
    await waitFor(() => expect(api.calls(SAVE_ROUTE)).toHaveLength(1))
    expect(api.last(SAVE_ROUTE)?.headers.get('If-Match')).toBe(`"${CANVAS_SHA}"`)
    expect(lastBody(api).document.nodes as unknown[]).toHaveLength(8)
    // Saved: nothing left to save, so the palette command is off again.
    await waitFor(() => expect(paletteSave).toBeDisabled())
  })

  it('test_canvas_board_palette_save_off_in_read_only_vault', async () => {
    renderBoard(canvasDocFixture(), {}, true, true)
    await screen.findByText('bold', MARKDOWN_BOLD)
    expect(screen.getByRole('button', { name: 'palette save' })).toHaveAttribute('title', 'The vault is read-only.')
  })
})
