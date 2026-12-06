import { markdown } from '@codemirror/lang-markdown'
import { EditorState } from '@codemirror/state'
import { knapOverlay, knapTokens } from '@/components/editor/knapOverlay'

describe('knapOverlay', () => {
  it('test_knap_tokens_span_lines_and_name_filters', () => {
    const doc = '# {{ title | trim }}\n{# multi\nline #}\n{% for c in items %}- {{ c }}{% endfor %}\n'
    const tokens = knapTokens(doc.split('\n')).map((token) => [doc.slice(token.from, token.to), token.type])
    expect(tokens).toContainEqual(['title', 'variable'])
    expect(tokens).toContainEqual(['trim', 'variable-2'])
    expect(tokens).toContainEqual(['for', 'keyword'])
    expect(tokens.filter(([, type]) => type === 'comment').map(([text]) => text)).toEqual(['{# multi', 'line #}'])
  })

  it('test_knap_overlay_rebuilds_on_document_change', () => {
    const state = EditorState.create({ doc: '# {{ a }}\n', extensions: [markdown(), knapOverlay] })
    const before = state.field(knapOverlay).size
    const next = state.update({ changes: { from: 0, insert: '{{ x }}\n' } }).state
    expect(next.field(knapOverlay).size).toBeGreaterThan(before)
  })
})
