import { getUi, initUi } from '@/lib/store'
import {
  bindNavigation,
  canvasUrl,
  headingOf,
  openNote,
  openNoteByName,
  openVaultPath,
  workspaceUrl,
  type NavigationTarget,
} from '@/nav'
import { envelope, json, mockApi } from '@/test/api'

let navigate: ReturnType<typeof vi.fn<NavigationTarget['navigate']>>
let unbind: () => void

beforeEach(() => {
  initUi({ language: 'en' })
  navigate = vi.fn<NavigationTarget['navigate']>()
  unbind = bindNavigation({ navigate })
})

afterEach(() => unbind())

describe('nav', () => {
  it('test_open_note_navigates_to_workspace_with_encoded_path', () => {
    openNote('17_Systems/SYS #1 계.md')
    expect(navigate).toHaveBeenCalledWith(`/workspace?path=${encodeURIComponent('17_Systems/SYS #1 계.md')}`)
    expect(workspaceUrl('a.md')).toBe('/workspace?path=a.md')
    expect(canvasUrl('b/c.canvas')).toBe('/lineage?canvas=b%2Fc.canvas')
  })

  it('test_open_note_by_name_md_opens_path_from_resolve_with_from', async () => {
    const api = mockApi({ 'GET /api/notes/resolve': json({ path: '17_Systems/SYS-001.md', ambiguous: false }) })
    await expect(openNoteByName('SYS-001', 'notes/a.md')).resolves.toEqual({
      kind: 'note',
      path: '17_Systems/SYS-001.md',
    })
    expect(Object.fromEntries(api.last()?.query ?? [])).toEqual({ target: 'SYS-001', from: 'notes/a.md' })
    expect(navigate).toHaveBeenCalledWith(workspaceUrl('17_Systems/SYS-001.md'))
  })

  it('test_open_note_by_name_canvas_goes_to_lineage', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: 'boards/plan.canvas', ambiguous: false }) })
    await openNoteByName('plan.canvas')
    expect(navigate).toHaveBeenCalledWith(canvasUrl('boards/plan.canvas'))
  })

  it('test_open_note_by_name_other_file_only_notifies', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: 'files/paper.pdf', ambiguous: false }) })
    await expect(openNoteByName('paper.pdf')).resolves.toEqual({ kind: 'file', path: 'files/paper.pdf' })
    expect(navigate).not.toHaveBeenCalled()
    expect(getUi().notices.at(-1)?.text).toContain('files/paper.pdf')
  })

  it('test_open_note_by_name_ambiguous_opens_chooser', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: null, ambiguous: true }) })
    await expect(openNoteByName('Plan')).resolves.toEqual({ kind: 'ambiguous', path: null })
    expect(getUi().modal).toEqual({ kind: 'noteChooser', target: 'Plan' })
    expect(navigate).not.toHaveBeenCalled()
  })

  it('test_open_note_by_name_missing_reports_not_found', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: null, ambiguous: false }) })
    await openNoteByName('Nothing')
    expect(getUi().notices.at(-1)).toMatchObject({ tone: 'warning', text: 'No note named “Nothing” was found.' })
  })

  it('test_open_note_with_heading_passes_heading_as_router_state', () => {
    openNote('a.md', 'Result')
    expect(navigate).toHaveBeenCalledWith('/workspace?path=a.md', { state: { heading: 'Result' } })
    expect(openVaultPath('b.md', 'Plan')).toBe(true)
    expect(navigate).toHaveBeenLastCalledWith('/workspace?path=b.md', { state: { heading: 'Plan' } })
    // A canvas has no headings: the heading is dropped.
    openVaultPath('c.canvas', 'Plan')
    expect(navigate).toHaveBeenLastCalledWith(canvasUrl('c.canvas'))
  })

  it('test_open_note_by_name_heading_opens_note_with_heading_state', async () => {
    const api = mockApi({ 'GET /api/notes/resolve': json({ path: '17_Systems/SYS-001.md', ambiguous: false }) })
    await expect(openNoteByName('SYS-001', 'notes/a.md', 'Result')).resolves.toEqual({
      kind: 'note',
      path: '17_Systems/SYS-001.md',
    })
    expect(Object.fromEntries(api.last()?.query ?? [])).toEqual({ target: 'SYS-001', from: 'notes/a.md' })
    expect(navigate).toHaveBeenCalledWith(workspaceUrl('17_Systems/SYS-001.md'), { state: { heading: 'Result' } })
  })

  it('test_open_note_by_name_block_reference_opens_note_only', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: 'a.md', ambiguous: false }) })
    await openNoteByName('A', undefined, '^block-1')
    expect(navigate).toHaveBeenCalledWith(workspaceUrl('a.md'))
  })

  it('test_open_note_by_name_ambiguous_keeps_heading_for_chooser', async () => {
    mockApi({ 'GET /api/notes/resolve': json({ path: null, ambiguous: true }) })
    await openNoteByName('Plan', undefined, 'Goals')
    expect(getUi().modal).toEqual({ kind: 'noteChooser', target: 'Plan#Goals' })
    expect(getUi().notices.at(-1)?.text).toBe('Several notes are named “Plan”. Choose one.')
  })

  it('test_heading_of_reads_only_a_non_empty_heading_string', () => {
    expect(headingOf({ heading: 'Result' })).toBe('Result')
    expect(headingOf({ heading: '' })).toBeNull()
    expect(headingOf({ heading: 3 })).toBeNull()
    expect(headingOf(null)).toBeNull()
    expect(headingOf(undefined)).toBeNull()
    expect(headingOf('Result')).toBeNull()
  })

  it('test_open_note_by_name_api_error_reports_code_message', async () => {
    mockApi({ 'GET /api/notes/resolve': envelope(503, 'index_not_ready') })
    await expect(openNoteByName('SYS-001')).resolves.toEqual({ kind: 'error', path: null })
    expect(getUi().notices.at(-1)?.text).toBe('The search index is still being built.')
  })
})
