import type { FieldDef, Property } from '@/api/types'
import {
  STATUS_COLOR_CLASS,
  datetimeInputValue,
  emptyValueFor,
  enumOptions,
  keyLineOffset,
  linkTarget,
  numberValue,
  readStatusColors,
  rowType,
  toLinkValue,
} from '@/components/editor/propertyValues'

function field(overrides: Partial<FieldDef>): FieldDef {
  return {
    key: 'k',
    type: 'text',
    label: { ko: 'k', en: 'k' },
    values: null,
    link_to: null,
    options_filter: null,
    default: null,
    default_query: null,
    unit: null,
    owner: 'human',
    in_form: true,
    required_when: null,
    inverse_of: null,
    ...overrides,
  }
}

function property(overrides: Partial<Property>): Property {
  return { key: 'k', type: 'text', value: '', raw: '""', declared: false, issue: null, ...overrides }
}

describe('propertyValues', () => {
  it('test_row_type_prefers_declared_field_type', () => {
    expect(rowType(property({ type: 'text' }), field({ type: 'number' }))).toBe('number')
    expect(rowType(property({ type: 'link' }), undefined)).toBe('link')
    expect(rowType(undefined, field({ type: 'link_list' }))).toBe('link_list')
  })

  it('test_link_values_wrap_and_unwrap_brackets', () => {
    expect(linkTarget('[[SYS-001]]')).toBe('SYS-001')
    expect(linkTarget('[[folder/Note|alias]]')).toBe('folder/Note|alias')
    expect(linkTarget('plain')).toBe('plain')
    expect(linkTarget(null)).toBe('')
    expect(toLinkValue(' SYS-001 ')).toBe('[[SYS-001]]')
    expect(toLinkValue('')).toBeNull()
  })

  it('test_number_input_becomes_number_or_null', () => {
    expect(numberValue('1.5e-3')).toBe(0.0015)
    expect(numberValue('')).toBeNull()
    expect(numberValue('abc')).toBeUndefined()
  })

  it('test_datetime_input_always_has_seconds', () => {
    expect(datetimeInputValue('2026-12-06T09:30')).toBe('2026-12-06T09:30:00')
    expect(datetimeInputValue('2026-12-06T09:30:15')).toBe('2026-12-06T09:30:15')
    expect(datetimeInputValue('')).toBeNull()
  })

  it('test_empty_value_per_type', () => {
    expect(emptyValueFor('text')).toBe('')
    expect(emptyValueFor('list')).toEqual([])
    expect(emptyValueFor('link_list')).toEqual([])
    expect(emptyValueFor('number')).toBeNull()
    expect(emptyValueFor('link')).toBeNull()
  })

  it('test_enum_options_accept_strings_and_objects', () => {
    const options = enumOptions(
      field({ values: ['raw', { value: 'ok', label: { ko: '정상', en: 'OK' }, file_label: null }] }),
      'en',
    )
    expect(options).toEqual([
      { value: 'raw', label: 'raw' },
      { value: 'ok', label: 'OK' },
    ])
  })

  it('test_status_colors_read_from_profile_entities', () => {
    const profile = { entities: { system: { status_colors: { prepared: '5', retired: '1', bad: 'x' } } } }
    expect(readStatusColors(profile, 'system')).toEqual({ prepared: '5', retired: '1' })
    expect(readStatusColors(profile, 'sim_input')).toEqual({})
    expect(readStatusColors(null, 'system')).toEqual({})
    expect(STATUS_COLOR_CLASS['5']).toBe('bg-canvas-5')
  })

  it('test_key_line_offset_finds_key_inside_frontmatter_only', () => {
    const text = '---\ntitle: x\nsystem: [[S]]\n---\nsystem: body\n'
    expect(keyLineOffset(text, 'system')).toBe('---\ntitle: x\n'.length)
    expect(keyLineOffset(text, 'missing')).toBeNull()
    expect(keyLineOffset('no frontmatter', 'title')).toBeNull()
  })
})
