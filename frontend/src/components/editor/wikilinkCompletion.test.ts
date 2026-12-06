import { CompletionContext, type Completion, type CompletionResult } from '@codemirror/autocomplete'
import { EditorState } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import {
  frontmatterEnd,
  wikilinkCompletionSource,
  type NoteSearch,
  type NoteSuggestion,
} from '@/components/editor/wikilinkCompletion'

const NOTES: NoteSuggestion[] = [
  { label: 'G-JJ-001', insert: 'G-JJ-001', detail: 'device' },
  { label: 'G-JJ-003', insert: 'devices/G-JJ-003', detail: 'device' },
]

function searchSpy(): { search: NoteSearch; calls: { query: string; embed: boolean; signal: AbortSignal }[] } {
  const calls: { query: string; embed: boolean; signal: AbortSignal }[] = []
  const search: NoteSearch = async (query, opts) => {
    calls.push({ query, ...opts })
    return NOTES.filter((note) => note.label.toLowerCase().includes(query.toLowerCase()))
  }
  return { search, calls }
}

function contextAt(doc: string, pos = doc.length): CompletionContext {
  return new CompletionContext(EditorState.create({ doc }), pos, false)
}

function applyOption(view: EditorView, result: CompletionResult, index: number): void {
  const option: Completion | undefined = result.options[index]
  if (option === undefined || typeof option.apply !== 'function') throw new Error('no apply function')
  option.apply(view, option, result.from, result.to ?? view.state.selection.main.head)
}

describe('wikilinkCompletionSource', () => {
  it('test_open_wikilink_queries_server_without_filtering', async () => {
    const { search, calls } = searchSpy()
    const result = await wikilinkCompletionSource(search)(contextAt('see [[g-jj'))
    expect(result?.from).toBe('see [['.length)
    expect(result?.filter).toBe(false)
    expect(result?.options.map((option) => option.label)).toEqual(['G-JJ-001', 'G-JJ-003'])
    expect(calls[0]).toMatchObject({ query: 'g-jj', embed: false })
  })

  it('test_embed_prefix_sets_embed_true', async () => {
    const { search, calls } = searchSpy()
    await wikilinkCompletionSource(search)(contextAt('![[IV'))
    expect(calls[0]).toMatchObject({ query: 'IV', embed: true })
  })

  it('test_outside_wikilink_or_after_alias_or_heading_returns_null', async () => {
    const { search, calls } = searchSpy()
    const source = wikilinkCompletionSource(search)
    expect(await source(contextAt('plain text'))).toBeNull()
    expect(await source(contextAt('[[done]] more'))).toBeNull()
    expect(await source(contextAt('[[Note|ali'))).toBeNull()
    expect(await source(contextAt('[[Note#Head'))).toBeNull()
    expect(calls).toHaveLength(0)
  })

  it('test_failed_search_yields_no_completions', async () => {
    const failing: NoteSearch = () => Promise.reject(new Error('offline'))
    expect(await wikilinkCompletionSource(failing)(contextAt('[[x'))).toBeNull()
  })

  it('test_aborted_completion_aborts_search_signal', async () => {
    let seen: AbortSignal | null = null
    const slow: NoteSearch = (_query, { signal }) => {
      seen = signal
      return new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))))
    }
    const context = contextAt('[[slow')
    const pending = wikilinkCompletionSource(slow)(context)
    // CompletionContext exposes its abort listeners only to the completion plugin; simulate it.
    const internals = context as unknown as { abortListeners: (() => void)[] | null }
    internals.abortListeners?.forEach((listener) => listener())
    internals.abortListeners = null
    expect(await pending).toBeNull()
    expect((seen as AbortSignal | null)?.aborted).toBe(true)
  })

  it('test_body_insert_uses_insert_text_and_skips_existing_brackets', async () => {
    const { search } = searchSpy()
    const doc = 'see [[G-JJ-0]] end'
    const pos = 'see [[G-JJ-0'.length
    const view = new EditorView({ state: EditorState.create({ doc, selection: { anchor: pos } }) })
    const result = await wikilinkCompletionSource(search)(new CompletionContext(view.state, pos, false))
    if (result === null) throw new Error('no completions')
    applyOption(view, result, 1)
    expect(view.state.doc.toString()).toBe('see [[devices/G-JJ-003]] end')
    expect(view.state.selection.main.head).toBe('see [[devices/G-JJ-003]]'.length)
    view.destroy()
  })

  it('test_body_insert_adds_closing_brackets_when_missing', async () => {
    const { search } = searchSpy()
    const doc = 'see [[G-JJ-00'
    const view = new EditorView({ state: EditorState.create({ doc, selection: { anchor: doc.length } }) })
    const result = await wikilinkCompletionSource(search)(new CompletionContext(view.state, doc.length, false))
    if (result === null) throw new Error('no completions')
    applyOption(view, result, 0)
    expect(view.state.doc.toString()).toBe('see [[G-JJ-001]]')
    view.destroy()
  })
})

describe('frontmatterEnd', () => {
  it('test_frontmatter_end_found_after_closing_fence', () => {
    expect(frontmatterEnd(EditorState.create({ doc: '---\na: 1\n---\nbody' }).doc)).toBe('---\na: 1\n---'.length)
  })

  it('test_frontmatter_without_closing_fence_or_opening_is_null', () => {
    expect(frontmatterEnd(EditorState.create({ doc: '---\na: 1\nbody' }).doc)).toBeNull()
    expect(frontmatterEnd(EditorState.create({ doc: 'body\n---\n' }).doc)).toBeNull()
  })

  it('test_frontmatter_after_bom_is_found', () => {
    expect(frontmatterEnd(EditorState.create({ doc: '﻿---\na: 1\n---\n' }).doc)).toBe('﻿---\na: 1\n---'.length)
  })
})
