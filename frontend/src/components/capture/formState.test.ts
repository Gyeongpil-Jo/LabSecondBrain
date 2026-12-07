import type { FormField, FormSchema, LinkOptions } from '@/api/types'
import {
  applyLinkDefault,
  datetimeInputValue,
  initialValues,
  isEmptyValue,
  linkFields,
  nameTokenMissing,
  orderedOptions,
  parseNumberInput,
  renderRequest,
  valuesWithout,
} from '@/components/capture/formState'

function field(overrides: Partial<FormField> & Pick<FormField, 'key'>): FormField {
  return {
    type: 'text',
    label: { ko: overrides.key, en: overrides.key },
    required: false,
    required_when: null,
    name_token: false,
    widget: 'text',
    values: null,
    unit: null,
    link_to: null,
    default: null,
    dynamic_options: false,
    dynamic_default: false,
    ...overrides,
  }
}

function schema(fields: FormField[], overrides: Partial<FormSchema> = {}): FormSchema {
  return {
    form: { kind: 'entity', id: 'sim_run' },
    action: 'create',
    entity: 'sim_run',
    title: { ko: '시뮬레이션 런', en: 'Simulation run' },
    name_input: null,
    target: null,
    fields,
    ...overrides,
  }
}

function options(overrides: Partial<LinkOptions> = {}): LinkOptions {
  return { options: [], preferred: [], default: null, ...overrides }
}

describe('formState', () => {
  it('test_initial_values_use_field_default_or_empty_value_per_widget', () => {
    const values = initialValues(
      schema([
        field({ key: 'title' }),
        field({ key: 'date', widget: 'date', default: '2026-12-06' }),
        field({ key: 'count', widget: 'number' }),
        field({ key: 'ok', widget: 'tristate' }),
        field({ key: 'tags', widget: 'list' }),
        field({ key: 'parents', widget: 'notes' }),
        field({ key: 'system', widget: 'note' }),
      ]),
    )
    expect(values).toEqual({ title: '', date: '2026-12-06', count: null, ok: null, tags: [], parents: [], system: '' })
  })

  it('test_empty_values_include_uncertain_marker', () => {
    for (const value of [null, undefined, '', '  ', [], '⟦?⟧']) expect(isEmptyValue(value)).toBe(true)
    for (const value of ['a', 0, false, ['x']]) expect(isEmptyValue(value)).toBe(false)
  })

  it('test_name_token_missing_checks_token_fields_and_name_input', () => {
    const form = schema([field({ key: 'input', name_token: true }), field({ key: 'note' })])
    expect(nameTokenMissing(form, { input: '', note: 'x' }, '')).toBe(true)
    expect(nameTokenMissing(form, { input: 'INP-261110-01', note: '' }, '')).toBe(false)
    const named = schema([field({ key: 'note' })], { name_input: { example: 'SYS-003', pattern: null } })
    expect(nameTokenMissing(named, { note: '' }, ' ')).toBe(true)
    expect(nameTokenMissing(named, { note: '' }, 'SYS-003')).toBe(false)
  })

  it('test_link_default_fills_untouched_field_only', () => {
    const input = field({ key: 'input', widget: 'note', dynamic_default: true })
    const values = { input: '' }
    expect(applyLinkDefault(values, new Set(), input, options({ default: 'INP-261110-01' }))).toEqual({
      input: 'INP-261110-01',
    })
    expect(applyLinkDefault(values, new Set(['input']), input, options({ default: 'INP-261110-01' }))).toBe(values)
    // A dynamic default that no longer has exactly one match empties the untouched field.
    expect(applyLinkDefault({ input: 'INP-261110-01' }, new Set(), input, options())).toEqual({ input: '' })
    const parents = field({ key: 'parents', widget: 'notes' })
    expect(applyLinkDefault({ parents: [] }, new Set(), parents, options({ default: 'P-1' }))).toEqual({
      parents: ['P-1'],
    })
    // A static link field keeps its value when the server has no default.
    const stat = field({ key: 'project', widget: 'note' })
    const kept = { project: 'Hub' }
    expect(applyLinkDefault(kept, new Set(), stat, options())).toBe(kept)
  })

  it('test_ordered_options_put_preferred_first_and_mark_them', () => {
    const list = orderedOptions(
      options({
        options: [
          { name: 'A', path: 'a.md', title: 'A', type: 'sim_input', status: null },
          { name: 'B', path: 'b.md', title: 'B', type: 'sim_input', status: null },
          { name: 'C', path: 'c.md', title: 'C', type: 'sim_input', status: null },
        ],
        preferred: ['C', 'B'],
      }),
    )
    expect(list.map((item) => [item.option.name, item.preferred])).toEqual([
      ['C', true],
      ['B', true],
      ['A', false],
    ])
  })

  it('test_render_request_sends_name_and_target_only_when_they_apply', () => {
    const create = schema([field({ key: 'a' })], { name_input: { example: null, pattern: null } })
    expect(renderRequest(create, { a: 'x' }, ' N-1 ', '')).toEqual({
      form: create.form,
      name: 'N-1',
      values: { a: 'x' },
    })
    expect(renderRequest(create, { a: 'x' }, '', '')).toEqual({ form: create.form, values: { a: 'x' } })
    const patch = schema([field({ key: 'status' })], {
      action: 'patch',
      form: { kind: 'action', id: 'set_system_status' },
      target: { entity: 'system', filter: null },
    })
    expect(renderRequest(patch, { status: 'retired' }, 'ignored', '17_Systems/SYS-001.md')).toEqual({
      form: patch.form,
      values: { status: 'retired' },
      target: '17_Systems/SYS-001.md',
    })
  })

  it('test_input_helpers_convert_numbers_datetimes_and_drop_own_key', () => {
    expect(parseNumberInput('')).toBeNull()
    expect(parseNumberInput('1.5')).toBe(1.5)
    expect(parseNumberInput('abc')).toBeNull()
    expect(datetimeInputValue('2026-12-06T10:12')).toBe('2026-12-06T10:12:00')
    expect(datetimeInputValue('2026-12-06T10:12:30')).toBe('2026-12-06T10:12:30')
    expect(datetimeInputValue('')).toBe('')
    expect(valuesWithout({ a: 1, b: 2 }, 'a')).toEqual({ b: 2 })
    const form = schema([
      field({ key: 'system', widget: 'note' }),
      field({ key: 'x' }),
      field({ key: 'ps', widget: 'notes' }),
    ])
    expect(linkFields(form).map((item) => item.key)).toEqual(['system', 'ps'])
  })
})
