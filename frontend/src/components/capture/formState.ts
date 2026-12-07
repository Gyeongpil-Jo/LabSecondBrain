// Pure helpers for the generated Quick Capture form (06 7.1, 01 3.2). Values are
// the "passed values" of 01 3.1: links are bare note names, empty means
// "" / [] / null.

import type { FormField, FormSchema, Json, LinkOption, LinkOptions, RenderRequest } from '@/api/types'

export type FormValues = Record<string, Json>

/** D-05: the server writes this marker into empty required keys. */
export const UNCERTAIN_MARKER = '⟦?⟧'

/** The value an untouched, empty field sends for its widget. */
export function emptyValue(field: FormField): Json {
  switch (field.widget) {
    case 'notes':
    case 'list':
      return []
    case 'number':
    case 'tristate':
      return null
    default:
      return ''
  }
}

/** Field defaults come resolved from the server ($today, $now); the rest start empty. */
export function initialValues(schema: FormSchema): FormValues {
  const values: FormValues = {}
  for (const field of schema.fields) values[field.key] = field.default ?? emptyValue(field)
  return values
}

/** 01 3.1: missing, null, blank text, [] and the uncertain marker are all empty. */
export function isEmptyValue(value: Json | undefined): boolean {
  if (value === undefined || value === null) return true
  if (typeof value === 'string') return value.trim() === '' || value.trim() === UNCERTAIN_MARKER
  if (Array.isArray(value)) return value.length === 0
  return false
}

/** 06 7.1 step 5: a file-name token or the note name itself is empty, so nothing can be created. */
export function nameTokenMissing(schema: FormSchema, values: FormValues, name: string): boolean {
  if (schema.action === 'create' && schema.name_input !== null && name.trim() === '') return true
  return schema.fields.some((field) => field.name_token && isEmptyValue(values[field.key]))
}

/** Fields whose choices come from POST /api/templates/link-options. */
export function linkFields(schema: FormSchema): FormField[] {
  return schema.fields.filter((field) => field.widget === 'note' || field.widget === 'notes')
}

/** The form values without one key: a field's own value does not re-query its options. */
export function valuesWithout(values: FormValues, key: string): FormValues {
  const rest: FormValues = { ...values }
  delete rest[key]
  return rest
}

function sameJson(a: Json | undefined, b: Json): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

/**
 * 06 7.1 step 3 / 01 3.3: the server's default goes in only while the person has
 * not touched the field. A dynamic default that has no single match empties an
 * untouched field. Returns `values` itself when nothing changes.
 */
export function applyLinkDefault(
  values: FormValues,
  touched: ReadonlySet<string>,
  field: FormField,
  options: LinkOptions,
): FormValues {
  if (touched.has(field.key)) return values
  let next: Json
  if (options.default !== null) next = field.widget === 'notes' ? [options.default] : options.default
  else if (field.dynamic_default) next = emptyValue(field)
  else return values
  if (sameJson(values[field.key], next)) return values
  return { ...values, [field.key]: next }
}

export type OrderedOption = { option: LinkOption; preferred: boolean }

/** `preferred` names first, in their order and marked; then the remaining options. */
export function orderedOptions(options: LinkOptions): OrderedOption[] {
  const byName = new Map(options.options.map((option) => [option.name, option]))
  const preferred: OrderedOption[] = []
  for (const name of options.preferred) {
    const option = byName.get(name)
    if (option !== undefined) preferred.push({ option, preferred: true })
  }
  const chosen = new Set(preferred.map((item) => item.option.name))
  const rest = options.options
    .filter((option) => !chosen.has(option.name))
    .map((option) => ({ option, preferred: false }))
  return [...preferred, ...rest]
}

/** The RenderRequest for preview and render: `name` only for name-input forms, `target` only for patch actions. */
export function renderRequest(schema: FormSchema, values: FormValues, name: string, target: string): RenderRequest {
  const request: RenderRequest = { form: schema.form, values }
  const trimmed = name.trim()
  if (schema.action === 'create' && schema.name_input !== null && trimmed !== '') request.name = trimmed
  if (schema.action === 'patch' && target !== '') request.target = target
  return request
}

/** '' gives null; text that is not a finite number gives null as well. */
export function parseNumberInput(text: string): number | null {
  if (text.trim() === '') return null
  const value = Number(text)
  return Number.isFinite(value) ? value : null
}

/** <input type="datetime-local"> may drop zero seconds; the server takes YYYY-MM-DDTHH:MM:SS (01 3.1). */
export function datetimeInputValue(text: string): string {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(text) ? `${text}:00` : text
}
