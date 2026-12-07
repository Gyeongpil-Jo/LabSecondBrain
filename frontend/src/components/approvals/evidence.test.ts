import { splitEvidence } from '@/components/approvals/evidence'

describe('splitEvidence', () => {
  it('test_split_evidence_counts_code_points_not_utf16_units', () => {
    // '🧪' is one code point but two UTF-16 units: slicing by UTF-16 index would shift the span.
    const text = '🧪 RMSD rises to 1.4 nm. Done'
    expect(splitEvidence(text, [2, 23])).toEqual({ before: '🧪 ', evidence: 'RMSD rises to 1.4 nm.', after: ' Done' })
  })

  it('test_split_evidence_real_backend_payload_with_astral_characters', () => {
    // Payload printed by the backend (GET /api/approvals/detail, NFD source normalised to NFC).
    const text = '🙂 단백질 𝛼 영역에서 나선이 조금 풀린다. 🧪 끝'
    expect(splitEvidence(text, [13, 24])).toEqual({
      before: '🙂 단백질 𝛼 영역에서 ',
      evidence: '나선이 조금 풀린다.',
      after: ' 🧪 끝',
    })
    // The same span read as UTF-16 offsets lands two units early.
    expect(text.slice(13, 24)).not.toBe('나선이 조금 풀린다.')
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
