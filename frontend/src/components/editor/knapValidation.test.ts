import type { KnapDiagnostic } from '@/api/types'
import { knapDiagnosticsToEditor } from '@/components/editor/knapValidation'

function diagnostic(line: number, column: number): KnapDiagnostic {
  return {
    severity: 'error',
    code: 'unknown_filter',
    message: 'Unknown filter',
    line,
    column,
    filter: null,
    record: null,
  }
}

describe('knapDiagnosticsToEditor', () => {
  it('test_line_and_column_from_one_become_offsets', () => {
    const text = 'ab\ncdef\n'
    expect(knapDiagnosticsToEditor(text, [diagnostic(2, 3)])).toEqual([
      { from: 5, to: 6, severity: 'error', message: 'Unknown filter (unknown_filter)' },
    ])
  })

  it('test_positions_outside_text_are_clamped', () => {
    const text = 'ab'
    const [first] = knapDiagnosticsToEditor(text, [diagnostic(9, 99)])
    expect(first).toMatchObject({ from: 2, to: 2 })
  })
})
