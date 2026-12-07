// `[[` completion fed by the server's name search (06 5.1). The server ranks
// the names, so CodeMirror does not filter them again.

import type { Completion, CompletionContext, CompletionResult, CompletionSource } from '@codemirror/autocomplete'
import type { Text } from '@codemirror/state'
import type { EditorView } from '@codemirror/view'

export type NoteSuggestion = { label: string; insert: string; detail?: string }
export type NoteSearch = (query: string, opts: { embed: boolean; signal: AbortSignal }) => Promise<NoteSuggestion[]>

/** `[[` or `![[` followed by a partial target up to the cursor; stops at `|`, `#`, brackets and line ends. */
export const OPEN_WIKILINK = /!?\[\[[^[\]\n|#]*$/

const FENCE = '---'
const BOM = '﻿'
const CLOSE = ']]'
const QUOTES = new Set(['"', "'"])

/**
 * End offset of the closing `---` line of a leading frontmatter block, or null
 * when the document does not start with one or the block is not closed.
 */
export function frontmatterEnd(doc: Text): number | null {
  if (doc.lines < 2) return null
  const first = doc.line(1).text
  if ((first.startsWith(BOM) ? first.slice(BOM.length) : first).trimEnd() !== FENCE) return null
  for (let number = 2; number <= doc.lines; number += 1) {
    const line = doc.line(number)
    if (line.text.trimEnd() === FENCE) return line.to
  }
  return null
}

function applySuggestion(insert: string, linkStart: number, inFrontmatter: boolean) {
  return (view: EditorView, _completion: Completion, from: number, to: number): void => {
    const { state } = view
    // closeBrackets() usually typed the closing `]]` already.
    const closed = state.sliceDoc(to, to + CLOSE.length) === CLOSE
    const end = closed ? to + CLOSE.length : to
    const quoted = linkStart > 0 && QUOTES.has(state.sliceDoc(linkStart - 1, linkStart))
    if (inFrontmatter && !quoted) {
      // 02 2.2: an unquoted wikilink in YAML is `unquoted_wikilink`; write the quoted form.
      const prefix = state.sliceDoc(linkStart, from)
      const text = `"${prefix}${insert}${CLOSE}"`
      view.dispatch({
        changes: { from: linkStart, to: end, insert: text },
        selection: { anchor: linkStart + text.length },
        userEvent: 'input.complete',
      })
      return
    }
    view.dispatch({
      changes: { from, to: end, insert: `${insert}${CLOSE}` },
      selection: { anchor: from + insert.length + CLOSE.length },
      userEvent: 'input.complete',
    })
  }
}

/** Completion source for `[[note names]]` and `![[file names]]`. */
export function wikilinkCompletionSource(search: NoteSearch): CompletionSource {
  return async (context: CompletionContext): Promise<CompletionResult | null> => {
    const open = context.matchBefore(OPEN_WIKILINK)
    if (open === null) return null
    const embed = open.text.startsWith('!')
    // linkStart is the `!` of an embed or the first `[`; from is the first character of the target.
    const linkStart = open.from
    const from = open.from + open.text.indexOf('[[') + 2
    const query = context.state.sliceDoc(from, context.pos)
    const fmEnd = frontmatterEnd(context.state.doc)
    const inFrontmatter = fmEnd !== null && context.pos <= fmEnd

    const controller = new AbortController()
    context.addEventListener('abort', () => controller.abort())
    let suggestions: NoteSuggestion[]
    try {
      suggestions = await search(query, { embed, signal: controller.signal })
    } catch {
      return null
    }
    if (context.aborted) return null

    return {
      from,
      filter: false,
      options: suggestions.map((note) => ({
        label: note.label,
        detail: note.detail,
        type: 'text',
        apply: applySuggestion(note.insert, linkStart, inFrontmatter),
      })),
    }
  }
}
