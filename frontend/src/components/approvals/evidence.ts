// evidence_span is a code point range [start, end) of slide_text (05 3.6,
// Python string offsets). Splitting with Array.from keeps characters outside
// the BMP whole; UTF-16 indices would shift the highlight (06 6.4).

export type EvidenceParts = { before: string; evidence: string; after: string }

/** The slide text cut around the evidence span, or null when there is no usable span. */
export function splitEvidence(slideText: string, span: readonly [number, number] | null): EvidenceParts | null {
  if (span === null) return null
  const [start, end] = span
  const chars = Array.from(slideText)
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || end > chars.length) {
    return null
  }
  return {
    before: chars.slice(0, start).join(''),
    evidence: chars.slice(start, end).join(''),
    after: chars.slice(end).join(''),
  }
}
