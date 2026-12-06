// Value shapes of the Properties panel (06 5.3, 02 2.2, 01 3.1). The panel
// sends values in these shapes and never serialises YAML itself.

import type { FieldDef, Json, Property, PropertyType, PropertyValue } from '@/api/types'
import { localize, type Language } from '@/i18n'

/** The type a row edits with: the profile declaration, else the type the server read. */
export function rowType(property: Property | undefined, field: FieldDef | undefined): PropertyType {
  return field?.type ?? property?.type ?? 'text'
}

const WIKILINK = /^\[\[([\s\S]*)\]\]$/

/** The text inside `[[...]]`; other strings are returned as they are. */
export function linkTarget(value: PropertyValue | undefined): string {
  if (typeof value !== 'string') return ''
  return WIKILINK.exec(value)?.[1] ?? value
}

/** `"[[name]]"` for a non-empty name, null for an empty one. */
export function toLinkValue(name: string): string | null {
  const trimmed = name.trim()
  return trimmed === '' ? null : `[[${trimmed}]]`
}

/** A number input's text as a number, null when empty and undefined when it is not a finite number. */
export function numberValue(input: string): number | null | undefined {
  const trimmed = input.trim()
  if (trimmed === '') return null
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : undefined
}

/** `<input type="datetime-local">` may drop zero seconds; the API wants YYYY-MM-DDTHH:MM:SS. */
export function datetimeInputValue(input: string): string | null {
  if (input === '') return null
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(input) ? `${input}:00` : input
}

/** The value a new key starts with ("속성 추가" and declared fields that are not in the file). */
export function emptyValueFor(type: PropertyType): PropertyValue {
  if (type === 'list' || type === 'link_list') return []
  if (type === 'text' || type === 'enum' || type === 'path') return ''
  return null
}

/** Types offered by "속성 추가" (06 5.3). */
export const ADDABLE_TYPES = ['text', 'number', 'bool', 'date', 'datetime', 'link', 'link_list', 'list'] as const
export type AddableType = (typeof ADDABLE_TYPES)[number]

export type EnumOption = { value: string; label: string }

export function enumOptions(field: FieldDef | undefined, language: Language): EnumOption[] {
  return (field?.values ?? []).map((item) =>
    typeof item === 'string'
      ? { value: item, label: item }
      : { value: item.value, label: localize(item.label, language) || item.value },
  )
}

/** JSON Canvas preset colours "1"–"6" as token classes (06 2.5). */
export const STATUS_COLOR_CLASS: Readonly<Record<string, string>> = {
  '1': 'bg-canvas-1',
  '2': 'bg-canvas-2',
  '3': 'bg-canvas-3',
  '4': 'bg-canvas-4',
  '5': 'bg-canvas-5',
  '6': 'bg-canvas-6',
}

function isObject(value: unknown): value is Record<string, Json> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** `profile.entities[<type>].status_colors` of GET /api/profiles/{id} (05 3.12); only known colours. */
export function readStatusColors(profile: unknown, type: string): Record<string, string> {
  if (!isObject(profile)) return {}
  const entities = profile.entities
  if (!isObject(entities)) return {}
  const entity = entities[type]
  if (!isObject(entity)) return {}
  const colors = entity.status_colors
  if (!isObject(colors)) return {}
  const out: Record<string, string> = {}
  for (const [value, color] of Object.entries(colors)) {
    if (typeof color === 'string' && STATUS_COLOR_CLASS[color] !== undefined) out[value] = color
  }
  return out
}

const FENCE = /^﻿?---\s*$/

/** Offset of the line `key:` inside the leading frontmatter block, for "원문에서 고치기". */
export function keyLineOffset(text: string, key: string): number | null {
  const lines = text.split('\n')
  if (lines.length < 2 || !FENCE.test(lines[0] ?? '')) return null
  let offset = (lines[0]?.length ?? 0) + 1
  for (let index = 1; index < lines.length; index += 1) {
    const line = lines[index] ?? ''
    if (/^---\s*$/.test(line)) return null
    const colon = line.indexOf(':')
    if (colon > 0 && line.slice(0, colon).trim() === key && !/^\s/.test(line)) return offset
    offset += line.length + 1
  }
  return null
}
