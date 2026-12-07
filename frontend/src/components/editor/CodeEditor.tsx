// CodeMirror 6 without a wrapper (06 5.1, D-23). The view is created once;
// value, language, theme, read-only and diagnostics are pushed into it with
// transactions and compartments. Loaded with React.lazy (06 2.1).

import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from '@codemirror/autocomplete'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { markdown, markdownLanguage } from '@codemirror/lang-markdown'
import { yaml, yamlFrontmatter, yamlLanguage } from '@codemirror/lang-yaml'
import { bracketMatching, indentOnInput, syntaxHighlighting } from '@codemirror/language'
import { lintGutter, setDiagnostics, type Diagnostic } from '@codemirror/lint'
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search'
import { Annotation, Compartment, EditorSelection, EditorState, type Extension } from '@codemirror/state'
import { drawSelection, EditorView, highlightActiveLine, keymap, lineNumbers } from '@codemirror/view'
import { classHighlighter } from '@lezer/highlight'
import { useEffect, useRef } from 'react'
import { knapOverlay } from '@/components/editor/knapOverlay'
import { wikilinkCompletionSource, type NoteSearch } from '@/components/editor/wikilinkCompletion'

export type { NoteSearch, NoteSuggestion } from '@/components/editor/wikilinkCompletion'

export type EditorLanguage = 'markdown' | 'yaml' | 'knap'

export type EditorDiagnostic = { from: number; to: number; severity: 'error' | 'warning'; message: string }

export interface CodeEditorProps {
  value: string
  onChange: (value: string) => void
  language: EditorLanguage
  dark?: boolean
  readOnly?: boolean
  className?: string
  searchNotes?: NoteSearch
  onSave?: (value: string) => void
  diagnostics?: EditorDiagnostic[]
}

/** Marks transactions that mirror the `value` prop, so they do not echo back through onChange. */
const External = Annotation.define<boolean>()

const NO_DIAGNOSTICS: EditorDiagnostic[] = []

function frontmatterMarkdown(): Extension {
  // The leading `---` block is highlighted as YAML, the rest as GFM Markdown.
  return yamlFrontmatter({ content: markdown({ base: markdownLanguage, completeHTMLTags: false }) })
}

function completionData(searchNotes: NoteSearch | undefined): Extension {
  if (searchNotes === undefined) return []
  const autocomplete = wikilinkCompletionSource(searchNotes)
  // Language data is per language: the body is Markdown and the frontmatter YAML, where link fields live.
  return [markdownLanguage.data.of({ autocomplete }), yamlLanguage.data.of({ autocomplete })]
}

export function languageExtension(language: EditorLanguage, searchNotes?: NoteSearch): Extension {
  switch (language) {
    case 'yaml':
      return yaml()
    case 'knap':
      return [frontmatterMarkdown(), knapOverlay, completionData(searchNotes)]
    case 'markdown':
      return [frontmatterMarkdown(), completionData(searchNotes)]
  }
}

/** Editor chrome uses the app's CSS variables, so it follows the theme without reconfiguration. */
const chrome = EditorView.theme({
  '&': { color: 'var(--fg)', backgroundColor: 'var(--surface)', height: '100%' },
  '.cm-content': { caretColor: 'var(--accent)' },
  '.cm-gutters': { backgroundColor: 'var(--surface-alt)', color: 'var(--muted)', border: 'none' },
  '.cm-tooltip': { backgroundColor: 'var(--surface)', color: 'var(--fg)', border: '1px solid var(--border)' },
})

/** The smallest replacement that turns `before` into `after`, so a cursor outside it stays put. */
export function minimalChange(before: string, after: string): { from: number; to: number; insert: string } {
  const limit = Math.min(before.length, after.length)
  let prefix = 0
  while (prefix < limit && before.charCodeAt(prefix) === after.charCodeAt(prefix)) prefix += 1
  let suffix = 0
  while (
    suffix < limit - prefix &&
    before.charCodeAt(before.length - 1 - suffix) === after.charCodeAt(after.length - 1 - suffix)
  ) {
    suffix += 1
  }
  return { from: prefix, to: before.length - suffix, insert: after.slice(prefix, after.length - suffix) }
}

function toDiagnostics(items: EditorDiagnostic[], length: number): Diagnostic[] {
  return items.map((item) => {
    const from = Math.max(0, Math.min(item.from, length))
    return { from, to: Math.max(from, Math.min(item.to, length)), severity: item.severity, message: item.message }
  })
}

/** Moves the cursor of the editor inside `host` to `offset`, scrolls it into view and focuses it. */
export function revealOffset(host: HTMLElement, offset: number): boolean {
  const view = EditorView.findFromDOM(host)
  if (view === null) return false
  const pos = Math.max(0, Math.min(offset, view.state.doc.length))
  view.dispatch({ selection: EditorSelection.cursor(pos), effects: EditorView.scrollIntoView(pos, { y: 'center' }) })
  view.focus()
  return true
}

export function CodeEditor(props: CodeEditorProps) {
  const {
    value,
    language,
    dark = false,
    readOnly = false,
    className = '',
    searchNotes,
    diagnostics = NO_DIAGNOSTICS,
  } = props
  const host = useRef<HTMLDivElement>(null)
  const viewRef = useRef<EditorView | null>(null)
  // The latest props, read by the long-lived view without recreating it.
  const latest = useRef(props)
  useEffect(() => {
    latest.current = props
  })
  const compartments = useRef({ language: new Compartment(), dark: new Compartment(), readOnly: new Compartment() })

  // Created once; the cleanup makes StrictMode's double mount safe.
  useEffect(() => {
    const parent = host.current
    if (parent === null) return
    const initial = latest.current
    const { language: languageC, dark: darkC, readOnly: readOnlyC } = compartments.current
    const view = new EditorView({
      parent,
      state: EditorState.create({
        doc: initial.value,
        extensions: [
          lineNumbers(),
          history(),
          drawSelection(),
          indentOnInput(),
          bracketMatching(),
          closeBrackets(),
          autocompletion({ activateOnTyping: true }),
          highlightActiveLine(),
          highlightSelectionMatches(),
          lintGutter(),
          EditorView.lineWrapping,
          syntaxHighlighting(classHighlighter),
          chrome,
          keymap.of([
            {
              key: 'Mod-s',
              preventDefault: true,
              run: (target) => {
                latest.current.onSave?.(target.state.doc.toString())
                return true
              },
            },
            ...closeBracketsKeymap,
            ...defaultKeymap,
            ...historyKeymap,
            ...searchKeymap,
            ...completionKeymap,
            indentWithTab,
          ]),
          languageC.of(languageExtension(initial.language, initial.searchNotes)),
          darkC.of(EditorView.darkTheme.of(initial.dark ?? false)),
          readOnlyC.of(EditorState.readOnly.of(initial.readOnly ?? false)),
          EditorView.updateListener.of((update) => {
            if (!update.docChanged) return
            if (update.transactions.some((transaction) => transaction.annotation(External))) return
            latest.current.onChange(update.state.doc.toString())
          }),
        ],
      }),
    })
    viewRef.current = view
    return () => {
      view.destroy()
      viewRef.current = null
    }
  }, [])

  // Controlled value: only touch the document when the prop really differs from it.
  useEffect(() => {
    const view = viewRef.current
    if (view === null) return
    const current = view.state.doc.toString()
    if (value === current) return
    view.dispatch({ changes: minimalChange(current, value), annotations: External.of(true) })
  }, [value])

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: compartments.current.language.reconfigure(languageExtension(language, searchNotes)),
    })
  }, [language, searchNotes])

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: [
        compartments.current.dark.reconfigure(EditorView.darkTheme.of(dark)),
        compartments.current.readOnly.reconfigure(EditorState.readOnly.of(readOnly)),
      ],
    })
  }, [dark, readOnly])

  useEffect(() => {
    const view = viewRef.current
    if (view === null) return
    view.dispatch(setDiagnostics(view.state, toDiagnostics(diagnostics, view.state.doc.length)))
  }, [diagnostics, value])

  return <div ref={host} className={`lsb-code-editor ${className}`} data-testid="code-editor" />
}

export default CodeEditor
