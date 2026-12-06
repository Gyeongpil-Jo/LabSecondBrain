// Text helpers of the Assistant screen (06 6.7): the slide section of an
// import note for the citation drawer and the wikilink targets of an answer
// that are resolved after the answer is complete (06 3.5).

/** 03 4.5: a slide section starts at a line `## Slide NN` (two or more digits). */
const SLIDE_HEADING = /^## Slide (\d{2,})$/

/**
 * The `## Slide NN` section of an import note whose number equals
 * `slideNumber`, from its heading up to the next slide heading, without
 * trailing blank lines. Null when the note has no such section.
 */
export function sliceSlideSection(text: string, slideNumber: number): string | null {
  const lines = text.split(/\r\n|\r|\n/)
  let start = -1
  let end = lines.length
  let fence: string | null = null
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    // Slide text sits in code fences (03 4.5); a heading-like line inside one is text.
    const marker = /^(`{3,}|~{3,})/.exec(line)?.[1]
    if (marker !== undefined) {
      if (fence === null) fence = marker
      else if (marker.charAt(0) === fence.charAt(0) && marker.length >= fence.length && line.trim() === marker) {
        fence = null
      }
      continue
    }
    if (fence !== null) continue
    const digits = SLIDE_HEADING.exec(line)?.[1]
    if (digits === undefined) continue
    if (start !== -1) {
      end = i
      break
    }
    if (Number.parseInt(digits, 10) === slideNumber) start = i
  }
  if (start === -1) return null
  const section = lines.slice(start, end)
  while (section.length > 1 && (section[section.length - 1] ?? '').trim() === '') section.pop()
  return section.join('\n')
}

const WIKILINK = /(!?)\[\[([^\]\n]*)\]\]/g

/**
 * Distinct targets of the `[[…]]` links in an answer, in order of appearance.
 * Embeds (`![[…]]`), empty targets and same-note headings (`[[#…]]`) are skipped;
 * `|alias` and `#heading` are cut off.
 */
export function wikilinkTargets(text: string): string[] {
  const targets = new Set<string>()
  for (const match of text.matchAll(WIKILINK)) {
    if (match[1] === '!') continue
    const inner = match[2] ?? ''
    const target = (inner.split('|')[0] ?? '').split('#')[0]?.trim() ?? ''
    if (target !== '') targets.add(target)
  }
  return [...targets]
}
