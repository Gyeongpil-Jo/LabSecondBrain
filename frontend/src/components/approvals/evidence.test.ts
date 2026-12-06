import { splitEvidence } from '@/components/approvals/evidence'

describe('splitEvidence', () => {
  it('test_split_evidence_counts_code_points_not_utf16_units', () => {
    // '🧪' is one code point but two UTF-16 units: slicing by UTF-16 index would shift the span.
    const text = '🧪 Tc rises to 1.7 K. Done'
    expect(splitEvidence(text, [2, 20])).toEqual({ before: '🧪 ', evidence: 'Tc rises to 1.7 K.', after: ' Done' })
  })

  it('test_split_evidence_null_span_gives_null', () => {
    expect(splitEvidence('abc', null)).toBeNull()
  })

  it('test_split_evidence_out_of_range_or_reversed_span_gives_null', () => {
    expect(splitEvidence('abc', [1, 9])).toBeNull()
    expect(splitEvidence('abc', [2, 1])).toBeNull()
    expect(splitEvidence('abc', [-1, 2])).toBeNull()
  })
})
