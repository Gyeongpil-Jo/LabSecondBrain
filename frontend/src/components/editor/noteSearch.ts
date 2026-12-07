// The NoteSearch the Workspace gives the editor (06 5.1): GET /api/notes/names
// with kind `note` for `[[` and `file` for `![[`.

import { suggestNames } from '@/api/notes'
import type { NameHit } from '@/api/types'
import { suggestionValue } from '@/components/common/NoteCombobox'
import type { NoteSearch, NoteSuggestion } from '@/components/editor/wikilinkCompletion'

const COMPLETION_LIMIT = 20

/** `insert` is the name when it is unique, else the path without `.md` (05 3.2). */
export function nameHitSuggestion(hit: NameHit): NoteSuggestion {
  return { label: hit.name, insert: suggestionValue(hit), detail: hit.unique ? (hit.type ?? undefined) : hit.path }
}

/** Empty queries ask nothing: the server needs at least one character. */
export const searchNoteNames: NoteSearch = async (query, { embed, signal }) => {
  if (query.trim() === '') return []
  const page = await suggestNames({ q: query, kind: embed ? 'file' : 'note', limit: COMPLETION_LIMIT }, signal)
  return page.items.map(nameHitSuggestion)
}
