// Obsidian Flavored Markdown parsing shared with the backend indexer (06 3.2, 3.3).
// Pure string functions: no DOM, no React. The shared vectors of 07 5.3
// (backend/tests/data/ofm/ofm_vectors.json) pin the results of extractWikilinks(),
// embedSize() and parseCallout() to the backend's.

/** One `[[…]]` or `![[…]]`, in the shape of the shared vectors. */
export type WikilinkRef = {
  embed: boolean
  /** Note or file name before `#`; '' for a same-note link such as `[[#Heading]]`. */
  target: string
  /** Everything after the first `#` (`Heading`, `^block-id`, `page=3`), or null. */
  subpath: string | null
  /** Text after the `|` divider (an alias, or an image size for embeds), or null. */
  display: string | null
}

export type WikilinkSegment =
  | { kind: 'text'; value: string }
  /** `inner` is the text between the brackets as written. */
  | { kind: 'link'; link: WikilinkRef; inner: string }

export type EmbedSize = { width: number | null; height: number | null }

/** Obsidian's callout types (06 3.3); every alias and unknown type maps to one of these. */
export const CALLOUT_CANONICAL = [
  'note',
  'abstract',
  'info',
  'todo',
  'tip',
  'success',
  'question',
  'warning',
  'failure',
  'danger',
  'bug',
  'example',
  'quote',
] as const
export type CalloutCanonical = (typeof CALLOUT_CANONICAL)[number]
export type CalloutFold = '+' | '-'

export type Callout = { type: string; canonical: CalloutCanonical; fold: CalloutFold | null; title: string | null }

/** Extensions drawn as `<img class="embed-image">` (06 3.2). */
export const IMAGE_EXTENSIONS: ReadonlySet<string> = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp'])

/** `[[inner]]` and `![[inner]]`; the inner text has no brackets or line breaks. */
const WIKILINK_PATTERN = /(!?)\[\[([^[\]\r\n]+)\]\]/g
/** The alias divider; `\|` is how a wikilink escapes it inside a GFM table cell. */
const DIVIDER_PATTERN = /\\?\|/
const SIZE_PATTERN = /^(\d+)(?:x(\d+))?$/
const CALLOUT_MARKER_PATTERN = /^\[!([^\]\s]+)\]([+-]?)[ \t]*/
const QUOTE_PREFIX_PATTERN = /^ {0,3}> ?/
const FENCE_PATTERN = /^ {0,3}(`{3,}|~{3,})(.*)$/
const MAX_FENCE_INDENT = 3

const CALLOUT_ALIASES: Readonly<Record<string, CalloutCanonical>> = {
  summary: 'abstract',
  tldr: 'abstract',
  hint: 'tip',
  important: 'tip',
  check: 'success',
  done: 'success',
  help: 'question',
  faq: 'question',
  caution: 'warning',
  attention: 'warning',
  fail: 'failure',
  missing: 'failure',
  error: 'danger',
  cite: 'quote',
}

function nonEmpty(value: string): string | null {
  return value === '' ? null : value
}

/** Parses the text between `[[` and `]]`. */
export function parseWikilink(inner: string, embed: boolean): WikilinkRef {
  const divider = DIVIDER_PATTERN.exec(inner)
  const pathPart = divider ? inner.slice(0, divider.index) : inner
  const display = divider ? nonEmpty(inner.slice(divider.index + divider[0].length).trim()) : null
  const hash = pathPart.indexOf('#')
  const target = (hash < 0 ? pathPart : pathPart.slice(0, hash)).trim()
  const subpath = hash < 0 ? null : nonEmpty(pathPart.slice(hash + 1).trim())
  return { embed, target, subpath, display }
}

/** Splits one plain string (a text node) into text and wikilinks. Links that point nowhere stay text. */
export function splitWikilinks(value: string): WikilinkSegment[] {
  const segments: WikilinkSegment[] = []
  let last = 0
  let pending = ''
  for (const match of value.matchAll(WIKILINK_PATTERN)) {
    const inner = match[2] ?? ''
    const link = parseWikilink(inner, match[1] === '!')
    if (link.target === '' && link.subpath === null) continue
    pending += value.slice(last, match.index)
    if (pending !== '') segments.push({ kind: 'text', value: pending })
    pending = ''
    segments.push({ kind: 'link', link, inner })
    last = match.index + match[0].length
  }
  pending += value.slice(last)
  if (pending !== '') segments.push({ kind: 'text', value: pending })
  return segments
}

/** Removes inline code spans (CommonMark backtick runs); an unmatched run stays as text. */
function stripInlineCode(text: string): string {
  let out = ''
  let index = 0
  while (index < text.length) {
    const open = text.indexOf('`', index)
    if (open < 0) break
    let runEnd = open
    while (text[runEnd] === '`') runEnd += 1
    const runLength = runEnd - open
    let search = runEnd
    let close = -1
    while (search < text.length) {
      const next = text.indexOf('`', search)
      if (next < 0) break
      let nextEnd = next
      while (text[nextEnd] === '`') nextEnd += 1
      if (nextEnd - next === runLength) {
        close = next
        break
      }
      search = nextEnd
    }
    if (close < 0) {
      out += text.slice(index, runEnd)
      index = runEnd
      continue
    }
    out += `${text.slice(index, open)} `
    index = close + runLength
  }
  return out + text.slice(index)
}

/** Drops fenced code blocks (``` and ~~~; an unclosed fence runs to the end), keeping other lines. */
function stripFences(markdown: string): string {
  const kept: string[] = []
  let open: { char: string; length: number } | null = null
  for (const line of markdown.split(/\r\n|\r|\n/)) {
    if (open === null) {
      const match = FENCE_PATTERN.exec(line)
      const marker = match?.[1]
      const char = marker?.charAt(0)
      if (marker === undefined || char === undefined || (char === '`' && (match?.[2] ?? '').includes('`'))) {
        kept.push(line)
        continue
      }
      open = { char, length: marker.length }
      continue
    }
    const rest = line.trimStart()
    if (line.length - rest.length > MAX_FENCE_INDENT) continue
    let run = 0
    while (rest[run] === open.char) run += 1
    if (run >= open.length && rest.slice(run).trim() === '') open = null
  }
  return kept.join('\n')
}

/** Every wikilink of a Markdown text, skipping code fences and inline code (02 9.3). */
export function extractWikilinks(markdown: string): WikilinkRef[] {
  return splitWikilinks(stripInlineCode(stripFences(markdown))).flatMap((segment) =>
    segment.kind === 'link' ? [segment.link] : [],
  )
}

/** `300` or `640x480` after the divider of an image embed; anything else gives no size. */
export function embedSize(display: string | null): EmbedSize {
  const match = display === null ? null : SIZE_PATTERN.exec(display.trim())
  if (!match) return { width: null, height: null }
  return { width: Number(match[1]), height: match[2] === undefined ? null : Number(match[2]) }
}

export function isImageTarget(target: string): boolean {
  const name = target.slice(target.lastIndexOf('/') + 1)
  const dot = name.lastIndexOf('.')
  if (dot <= 0) return false
  return IMAGE_EXTENSIONS.has(name.slice(dot + 1).toLowerCase())
}

export function canonicalCallout(type: string): CalloutCanonical {
  const lower = type.toLowerCase()
  if ((CALLOUT_CANONICAL as readonly string[]).includes(lower)) return lower as CalloutCanonical
  return CALLOUT_ALIASES[lower] ?? 'note'
}

/** `[!type]`, `[!type]+` or `[!type]-` at the start of a callout's first line; `length` covers the spaces after it. */
export function matchCalloutMarker(
  text: string,
): { type: string; canonical: CalloutCanonical; fold: CalloutFold | null; length: number } | null {
  const match = CALLOUT_MARKER_PATTERN.exec(text)
  if (!match) return null
  const type = (match[1] ?? '').toLowerCase()
  const fold = match[2] === '+' || match[2] === '-' ? match[2] : null
  return { type, canonical: canonicalCallout(type), fold, length: match[0].length }
}

/** A block quote whose first line is a callout marker, else null. */
export function parseCallout(markdown: string): Callout | null {
  const firstLine = markdown.split(/\r\n|\r|\n/, 1)[0] ?? ''
  const prefix = QUOTE_PREFIX_PATTERN.exec(firstLine)
  if (!prefix) return null
  const line = firstLine.slice(prefix[0].length)
  const marker = matchCalloutMarker(line)
  if (!marker) return null
  const { type, canonical, fold, length } = marker
  return { type, canonical, fold, title: nonEmpty(line.slice(length).trim()) }
}
