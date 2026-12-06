import { splitEvidence } from '@/components/approvals/evidence'

describe('splitEvidence', () => {
  it('test_split_evidence_counts_code_points_not_utf16_units', () => {
    // '🧪' is one code point but two UTF-16 units: slicing by UTF-16 index would shift the span.
    const text = '🧪 Tc rises to 1.7 K. Done'
    expect(splitEvidence(text, [2, 20])).toEqual({ before: '🧪 ', evidence: 'Tc rises to 1.7 K.', after: ' Done' })
  })

  it('test_split_evidence_real_backend_payload_with_astral_characters', () => {
    // Payload printed by the backend (GET /api/approvals/detail, NFD source normalised to NFC).
    const text = '🙂 그래핀 𝛼 시료에서 평평한 띠가 보인다. 🧪 끝'
    expect(splitEvidence(text, [13, 24])).toEqual({
      before: '🙂 그래핀 𝛼 시료에서 ',
      evidence: '평평한 띠가 보인다.',
      after: ' 🧪 끝',
    })
    // The same span read as UTF-16 offsets lands two units early.
    expect(text.slice(13, 24)).not.toBe('평평한 띠가 보인다.')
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
