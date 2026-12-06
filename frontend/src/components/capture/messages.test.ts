import { rowCodeText, templateWarning } from '@/components/capture/messages'

describe('capture messages', () => {
  it('test_row_code_text_known_row_codes_have_messages_in_both_languages', () => {
    expect(rowCodeText('en', 'bad_number')).toBe('Not a number.')
    expect(rowCodeText('ko', 'bad_number')).toBe('숫자가 아닙니다.')
    expect(rowCodeText('en', 'duplicate_in_upload')).toBe('Another row of this file gives the same note name.')
    expect(rowCodeText('ko', 'render_error')).toBe('템플릿이 이 행을 렌더링하지 못했습니다.')
  })

  it('test_row_code_text_unknown_code_falls_back_to_error_catalogue_then_raw_code', () => {
    expect(rowCodeText('en', 'too_many_render_errors')).toBe('Too many rows failed to render.')
    // core/batch_import.py sends bad_datetime for a datetime column (capture.rowCode).
    expect(rowCodeText('en', 'bad_datetime')).toBe(
      'Not a date and time in the form YYYY-MM-DD HH:MM[:SS] (a space or T between them).',
    )
    expect(rowCodeText('en', 'not_a_row_code')).toBe('not_a_row_code')
    expect(rowCodeText('ko', 'something_new')).toBe('something_new')
  })

  it('test_template_warning_known_code_gets_message_with_position_and_raw_detail', () => {
    const raw = '2:14 INVALID_FILTER_INPUT: Could not parse "garbage" as a date'
    expect(templateWarning('en', raw)).toEqual({
      text: 'Line 2, column 14: A template filter could not read a value and kept it as entered.',
      raw,
    })
    expect(templateWarning('ko', 'FILTER_WARNING').text).toBe('템플릿 필터가 문제를 알렸습니다.')
  })

  it('test_template_warning_unknown_code_or_free_text_is_shown_raw', () => {
    expect(templateWarning('en', '3:1 SOMETHING_NEW: odd')).toEqual({
      text: '3:1 SOMETHING_NEW: odd',
      raw: '3:1 SOMETHING_NEW: odd',
    })
    expect(templateWarning('ko', 'UNKNOWN_CODE').text).toBe('UNKNOWN_CODE')
    expect(templateWarning('en', 'raw_path file does not exist').text).toBe('raw_path file does not exist')
  })
})
