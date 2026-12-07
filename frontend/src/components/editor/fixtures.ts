// Test fixtures for the editor and Workspace tests. Not imported by app code.

import type { FieldDef, NoteDoc, Property, SaveResult } from '@/api/types'

export const SHA_A = 'a'.repeat(64)
export const SHA_B = 'b'.repeat(64)
export const SHA_C = 'c'.repeat(64)

export function fieldFixture(overrides: Partial<FieldDef> & Pick<FieldDef, 'key' | 'type'>): FieldDef {
  return {
    label: { ko: overrides.key, en: overrides.key },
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

export function propertyFixture(overrides: Partial<Property> & Pick<Property, 'key'>): Property {
  return { type: 'text', value: '', raw: '""', declared: true, issue: null, ...overrides }
}

export const SYSTEM_TEXT = '---\ntype: system\nstatus: "prepared"\n---\n# System SYS-002\n'

export function noteDocFixture(overrides: Partial<NoteDoc> = {}): NoteDoc {
  return {
    path: '17_Systems/SYS-002.md',
    name: 'SYS-002',
    sha256: SHA_A,
    mtime: '2026-12-06T09:00:00+09:00',
    size: SYSTEM_TEXT.length,
    text: SYSTEM_TEXT,
    body_offset: SYSTEM_TEXT.indexOf('# System'),
    fm_state: 'ok',
    fm_error: null,
    type: 'system',
    properties: [
      propertyFixture({ key: 'type', value: 'system', raw: 'system', declared: false }),
      propertyFixture({ key: 'status', type: 'enum', value: 'prepared', raw: '"prepared"' }),
    ],
    entity: {
      profile_id: 'computational-sim',
      type: 'system',
      label: { ko: '계', en: 'System' },
      fields: [
        fieldFixture({
          key: 'status',
          type: 'enum',
          label: { ko: '상태', en: 'Status' },
          values: ['prepared', 'in_use', 'retired'],
        }),
      ],
    },
    path_class: 'entity_note',
    generated: null,
    read_only: null,
    ...overrides,
  }
}

export function saveResultFixture(overrides: Partial<SaveResult> = {}): SaveResult {
  return {
    path: '17_Systems/SYS-002.md',
    name: 'SYS-002',
    sha256: SHA_B,
    mtime: '2026-12-06T09:05:00+09:00',
    changed: true,
    fm_state: 'ok',
    fm_error: null,
    ...overrides,
  }
}
