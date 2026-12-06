// Knap tag highlighting layered over Markdown (06 5.1). StreamLanguage.define(knapStreamParser)
// alone would make Knap the only language and drop the Markdown and YAML colours, so the
// document language stays Markdown and the same stream parser paints Knap tokens as marks.

import { RangeSetBuilder, StateField, type Text } from '@codemirror/state'
import { Decoration, EditorView, type DecorationSet } from '@codemirror/view'
import { knapStreamParser } from 'knap/codemirror'

export type KnapToken = {
  from: number
  to: number
  /** CodeMirror 5 style token name, e.g. `keyword`, `variable-2`, `comment`. */
  type: string
}

/** Runs the stream parser over whole lines; the parser state carries multi-line comments across lines. */
export function knapTokens(lines: Iterable<string>): KnapToken[] {
  const tokens: KnapToken[] = []
  const state = knapStreamParser.startState()
  let offset = 0
  for (const line of lines) {
    const stream = { string: line, pos: 0 }
    while (stream.pos < line.length) {
      const start = stream.pos
      const type = knapStreamParser.token(stream, state)
      // Never loop forever on a parser that did not advance.
      if (stream.pos === start) stream.pos += 1
      if (type) tokens.push({ from: offset + start, to: offset + stream.pos, type })
    }
    offset += line.length + 1
  }
  return tokens
}

const marks = new Map<string, Decoration>()

function markFor(type: string): Decoration {
  let mark = marks.get(type)
  if (mark === undefined) {
    const classes = type
      .split(' ')
      .filter((name) => name !== '')
      .map((name) => `cm-knap-${name}`)
      .join(' ')
    mark = Decoration.mark({ class: `cm-knap ${classes}` })
    marks.set(type, mark)
  }
  return mark
}

function build(doc: Text): DecorationSet {
  const builder = new RangeSetBuilder<Decoration>()
  for (const token of knapTokens(doc.iterLines())) builder.add(token.from, token.to, markFor(token.type))
  return builder.finish()
}

/** Re-tokenises the whole document on change; templates are a few kB, so this stays cheap. */
export const knapOverlay = StateField.define<DecorationSet>({
  create: (state) => build(state.doc),
  update: (decorations, transaction) => (transaction.docChanged ? build(transaction.newDoc) : decorations),
  provide: (field) => EditorView.decorations.from(field),
})
