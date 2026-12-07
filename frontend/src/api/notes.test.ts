import {
  createNote,
  getLineageSummary,
  getNote,
  getNoteLinks,
  getNoteTree,
  getPending,
  getRelatedSlides,
  patchProperties,
  resolveLink,
  saveNote,
  searchNotes,
  suggestNames,
  trashNote,
} from '@/api/notes'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)
const PATH = '17_Systems/SYS-001 #a.md'

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'get_note_tree_joins_kinds',
    route: 'GET /api/notes/tree',
    call: () => getNoteTree(['md', 'canvas', 'attachment']),
    query: { kinds: 'md,canvas,attachment' },
  },
  { name: 'get_note_tree_default_sends_no_kinds', route: 'GET /api/notes/tree', call: () => getNoteTree() },
  { name: 'get_note_sends_path_query', route: 'GET /api/notes/file', call: () => getNote(PATH), query: { path: PATH } },
  {
    name: 'save_note_puts_text_with_if_match',
    route: 'PUT /api/notes/file',
    call: () => saveNote(PATH, 'body', SHA),
    query: { path: PATH },
    body: { text: 'body' },
    ifMatch: SHA,
  },
  {
    name: 'patch_properties_sends_set_and_remove_with_if_match',
    route: 'PATCH /api/notes/properties',
    call: () => patchProperties(PATH, { set: [{ key: 'status', value: 'done' }], remove: ['old'] }, SHA),
    query: { path: PATH },
    body: { set: [{ key: 'status', value: 'done' }], remove: ['old'] },
    ifMatch: SHA,
  },
  {
    name: 'create_note_posts_path_and_text_without_if_match',
    route: 'POST /api/notes',
    call: () => createNote({ path: PATH, text: 'x' }),
    body: { path: PATH, text: 'x' },
  },
  {
    name: 'trash_note_posts_path_with_if_match',
    route: 'POST /api/notes/trash',
    call: () => trashNote(PATH, SHA),
    body: { path: PATH },
    ifMatch: SHA,
  },
  {
    name: 'search_notes_sends_all_parameters',
    route: 'GET /api/search',
    call: () =>
      searchNotes({ q: '단백질 복합체', mode: 'any', types: ['system'], folder: '17_Systems', limit: 20, offset: 40 }),
    query: { q: '단백질 복합체', mode: 'any', types: 'system', folder: '17_Systems', limit: '20', offset: '40' },
  },
  {
    name: 'suggest_names_sends_kind_and_types',
    route: 'GET /api/notes/names',
    call: () => suggestNames({ q: 'SIM-26', types: ['system', 'sim_run'], kind: 'any', limit: 50 }),
    query: { q: 'SIM-26', types: 'system,sim_run', kind: 'any', limit: '50' },
  },
  {
    name: 'get_note_links_sends_path',
    route: 'GET /api/notes/links',
    call: () => getNoteLinks(PATH),
    query: { path: PATH },
  },
  {
    name: 'resolve_link_sends_target_and_from',
    route: 'GET /api/notes/resolve',
    call: () => resolveLink('#Heading', PATH),
    query: { target: '#Heading', from: PATH },
  },
  {
    name: 'resolve_link_without_from_omits_it',
    route: 'GET /api/notes/resolve',
    call: () => resolveLink('SYS-001'),
    query: { target: 'SYS-001' },
  },
  {
    name: 'get_related_slides_sends_path',
    route: 'GET /api/notes/related-slides',
    call: () => getRelatedSlides(PATH),
    query: { path: PATH },
  },
  {
    name: 'get_lineage_summary_sends_path',
    route: 'GET /api/notes/lineage-summary',
    call: () => getLineageSummary(PATH),
    query: { path: PATH },
  },
  {
    name: 'get_pending_uses_id_segment',
    route: 'GET /api/pending/:id',
    call: () => getPending('abc123'),
    params: { id: 'abc123' },
  },
]

describe('notes api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
