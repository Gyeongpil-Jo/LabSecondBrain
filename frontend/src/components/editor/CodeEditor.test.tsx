import {
  CompletionContext,
  currentCompletions,
  startCompletion,
  type Completion,
  type CompletionResult,
  type CompletionSource,
} from '@codemirror/autocomplete'
import { diagnosticCount } from '@codemirror/lint'
import { EditorView } from '@codemirror/view'
import { fireEvent, render, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { CodeEditor, type CodeEditorProps } from '@/components/editor/CodeEditor'
import type { NoteSearch } from '@/components/editor/wikilinkCompletion'

const search: NoteSearch = async (query) =>
  ['G-JJ-001', 'G-JJ-003']
    .filter((name) => name.toLowerCase().includes(query.toLowerCase()))
    .map((name) => ({ label: name, insert: name, detail: 'device' }))

function viewOf(container: HTMLElement): EditorView {
  const view = EditorView.findFromDOM(container)
  if (view === null) throw new Error('no editor view')
  return view
}

function setCursor(view: EditorView, pos: number): void {
  view.dispatch({ selection: { anchor: pos } })
}

function completionSourcesAt(view: EditorView, pos: number): readonly CompletionSource[] {
  return view.state.languageDataAt<CompletionSource>('autocomplete', pos)
}

/** Asks the registered completion sources at `pos` and applies the option `label` as CodeMirror would. */
async function completeAt(view: EditorView, pos: number, label: string): Promise<void> {
  let result: CompletionResult | null = null
  for (const source of completionSourcesAt(view, pos)) {
    result = await source(new CompletionContext(view.state, pos, false))
    if (result !== null) break
  }
  if (result === null) throw new Error('no completion source answered')
  const option: Completion | undefined = result.options.find((item) => item.label === label)
  if (option === undefined || typeof option.apply !== 'function') throw new Error(`no option ${label}`)
  option.apply(view, option, result.from, result.to ?? pos)
}

function renderEditor(props: Partial<CodeEditorProps> = {}) {
  const onChange = vi.fn()
  const utils = render(<CodeEditor value="" onChange={onChange} language="markdown" {...props} />)
  return { ...utils, onChange, view: viewOf(utils.container) }
}

describe('CodeEditor', () => {
  it('test_editor_external_value_does_not_echo_on_change', () => {
    const onChange = vi.fn()
    const { container, rerender } = render(<CodeEditor value="first" onChange={onChange} language="markdown" />)
    const view = viewOf(container)
    rerender(<CodeEditor value="second value" onChange={onChange} language="markdown" />)
    expect(view.state.doc.toString()).toBe('second value')
    expect(onChange).not.toHaveBeenCalled()

    view.dispatch({ changes: { from: 0, insert: '>' }, userEvent: 'input.type' })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenLastCalledWith('>second value')
  })

  it('test_editor_external_value_keeps_cursor_outside_changed_range', () => {
    const { view, rerender, onChange } = renderEditor({ value: 'alpha\nbeta\ngamma' })
    setCursor(view, 2)
    rerender(<CodeEditor value="alpha\nbeta\ngamma changed" onChange={onChange} language="markdown" />)
    expect(view.state.selection.main.head).toBe(2)
  })

  it('test_editor_controlled_round_trip_keeps_typed_text', () => {
    function Controlled() {
      const [value, setValue] = useState('x')
      return <CodeEditor value={value} onChange={setValue} language="markdown" />
    }
    const { container } = render(<Controlled />)
    const view = viewOf(container)
    view.dispatch({ changes: { from: 1, insert: 'yz' }, selection: { anchor: 3 } })
    expect(view.state.doc.toString()).toBe('xyz')
    expect(view.state.selection.main.head).toBe(3)
  })

  it('test_editor_wikilink_completion_active_in_body_and_frontmatter', async () => {
    const doc = '---\ndevice: [[G-JJ\n---\nbody [[G-JJ'
    const frontmatterPos = '---\ndevice: [[G-JJ'.length
    const { view } = renderEditor({ value: doc, searchNotes: search })
    expect(completionSourcesAt(view, frontmatterPos).length).toBeGreaterThan(0)
    expect(completionSourcesAt(view, doc.length).length).toBeGreaterThan(0)

    for (const pos of [frontmatterPos, doc.length]) {
      setCursor(view, pos)
      startCompletion(view)
      await waitFor(() => expect(currentCompletions(view.state).map((option) => option.label)).toContain('G-JJ-003'))
    }
  })

  it('test_editor_frontmatter_completion_inserts_quoted_link', async () => {
    const doc = '---\ndevice: [[G-JJ\nquoted: "[[G-JJ\n---\nbody [[G-JJ'
    const { view } = renderEditor({ value: doc, searchNotes: search })

    await completeAt(view, doc.length, 'G-JJ-003')
    expect(view.state.doc.toString()).toBe('---\ndevice: [[G-JJ\nquoted: "[[G-JJ\n---\nbody [[G-JJ-003]]')

    const quotedPos = '---\ndevice: [[G-JJ\nquoted: "[[G-JJ'.length
    await completeAt(view, quotedPos, 'G-JJ-001')
    expect(view.state.doc.line(3).text).toBe('quoted: "[[G-JJ-001]]')

    await completeAt(view, '---\ndevice: [[G-JJ'.length, 'G-JJ-003')
    expect(view.state.doc.line(2).text).toBe('device: "[[G-JJ-003]]"')
  })

  it('test_editor_knap_mode_keeps_markdown_and_adds_knap_classes', async () => {
    const doc = '---\ntitle: {{ title | yaml }}\n---\n# Heading {{ name }}\n{% if x %}y{% endif %}\n'
    const { container } = renderEditor({ value: doc, language: 'knap' })
    await waitFor(() => expect(container.querySelector('.tok-heading')).not.toBeNull())
    expect(container.querySelector('.cm-knap-variable')).not.toBeNull()
    expect(container.querySelector('.cm-knap-keyword')).not.toBeNull()
    expect(container.querySelector('.tok-propertyName')).not.toBeNull()
  })

  it('test_editor_language_change_reconfigures_without_new_view', () => {
    const { view, rerender, onChange, container } = renderEditor({ value: '{{ a }}', language: 'markdown' })
    expect(container.querySelector('.cm-knap')).toBeNull()
    rerender(<CodeEditor value="{{ a }}" onChange={onChange} language="knap" />)
    expect(viewOf(container)).toBe(view)
    expect(container.querySelector('.cm-knap')).not.toBeNull()
  })

  it('test_editor_mod_s_calls_on_save_with_document', () => {
    const onSave = vi.fn()
    const { view } = renderEditor({ value: 'note text', onSave })
    const mac = /Mac|iPhone|iPad/.test(navigator.platform)
    fireEvent.keyDown(view.contentDOM, { key: 's', code: 'KeyS', keyCode: 83, ctrlKey: !mac, metaKey: mac })
    expect(onSave).toHaveBeenCalledWith('note text')
  })

  it('test_editor_read_only_and_diagnostics_follow_props', () => {
    const { view, rerender, onChange } = renderEditor({ value: 'abc', readOnly: true })
    expect(view.state.readOnly).toBe(true)
    rerender(
      <CodeEditor
        value="abc"
        onChange={onChange}
        language="markdown"
        diagnostics={[{ from: 0, to: 1, severity: 'error', message: 'bad' }]}
      />,
    )
    expect(view.state.readOnly).toBe(false)
    expect(diagnosticCount(view.state)).toBe(1)
  })
})
