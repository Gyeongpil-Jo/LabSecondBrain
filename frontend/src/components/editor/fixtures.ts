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

export const DEVICE_TEXT = '---\ntype: device\nstatus: "fabricated"\n---\n# Device G-JJ-003\n'

export function noteDocFixture(overrides: Partial<NoteDoc> = {}): NoteDoc {
  return {
    path: 'Devices/G-JJ-003.md',
    name: 'G-JJ-003',
    sha256: SHA_A,
    mtime: '2026-12-06T09:00:00+09:00',
    size: DEVICE_TEXT.length,
    text: DEVICE_TEXT,
    body_offset: DEVICE_TEXT.indexOf('# Device'),
    fm_state: 'ok',
    fm_error: null,
    type: 'device',
    properties: [
      propertyFixture({ key: 'type', value: 'device', raw: 'device', declared: false }),
      propertyFixture({ key: 'status', type: 'enum', value: 'fabricated', raw: '"fabricated"' }),
    ],
    entity: {
      profile_id: 'device-lineage-eln',
      type: 'device',
      label: { ko: '소자', en: 'Device' },
      fields: [
        fieldFixture({
          key: 'status',
          type: 'enum',
          label: { ko: '상태', en: 'Status' },
          values: ['fabricated', 'bonded', 'measured', 'dead'],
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
    path: 'Devices/G-JJ-003.md',
    name: 'G-JJ-003',
    sha256: SHA_B,
    mtime: '2026-12-06T09:05:00+09:00',
    changed: true,
    fm_state: 'ok',
    fm_error: null,
    ...overrides,
  }
}
