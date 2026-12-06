import { X } from 'lucide-react'
import { useId, useState, type KeyboardEvent, type ReactNode } from 'react'
import type { FormField, Json, LinkOptions } from '@/api/types'
import { hostPath, isAbsolutePathValue } from '@/components/common/PathText'
import { iconButtonClass, inputClass } from '@/components/common/styles'
import {
  datetimeInputValue,
  orderedOptions,
  parseNumberInput,
  type FormValues,
  type OrderedOption,
} from '@/components/capture/formState'
import { localize, useLanguage, useT } from '@/i18n'

/** Choices of one `note` / `notes` field from POST /api/templates/link-options. */
export type LinkFieldState = {
  options: LinkOptions | undefined
  loading: boolean
  /** The filter text sent as `q`. */
  query: string
  onQuery: (query: string) => void
}

export type FormFieldsProps = {
  fields: readonly FormField[]
  values: FormValues
  onChange: (key: string, value: Json) => void
  /** Per link field key. */
  links: Readonly<Record<string, LinkFieldState>>
  /** Messages attached to a field (422 codes with details.field). */
  errors?: Readonly<Record<string, string>>
  /** capabilities.roots.raw.host_display, joined to `path` values for display (D-13). */
  rawRoot?: string | null
  disabled?: boolean
}

function asText(value: Json | undefined): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number') return String(value)
  return ''
}

function asList(value: Json | undefined): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/** The generated Quick Capture inputs, one per FormField, by `widget` (06 7.1 step 2). */
export function FormFields({
  fields,
  values,
  onChange,
  links,
  errors = {},
  rawRoot,
  disabled = false,
}: FormFieldsProps) {
  return (
    <div className="flex flex-col gap-3">
      {fields.map((field) => (
        <FieldRow key={field.key} field={field} error={errors[field.key]}>
          {(id, describedBy) => (
            <FieldInput
              id={id}
              describedBy={describedBy}
              field={field}
              value={values[field.key]}
              onChange={(value) => onChange(field.key, value)}
              link={links[field.key]}
              rawRoot={rawRoot ?? null}
              disabled={disabled}
            />
          )}
        </FieldRow>
      ))}
    </div>
  )
}

function FieldRow({
  field,
  error,
  children,
}: {
  field: FormField
  error: string | undefined
  children: (id: string, describedBy: string | undefined) => ReactNode
}) {
  const t = useT()
  const language = useLanguage()
  const id = useId()
  const errorId = `${id}-error`
  const label = localize(field.label, language)
  return (
    <div className="flex flex-col gap-1" data-field={field.key}>
      <div className="flex flex-wrap items-baseline gap-2">
        <label htmlFor={id} className="text-sm font-medium text-fg">
          {label}
          {field.required && (
            <span className="ml-0.5 text-critical" title={t('capture.required')} aria-label={t('capture.required')}>
              *
            </span>
          )}
        </label>
        <span className="font-mono text-xs text-muted">{field.key}</span>
        {field.name_token && (
          <span className="rounded border border-border px-1.5 text-xs text-muted">{t('capture.nameToken')}</span>
        )}
        {field.required_when !== null && (
          <span className="text-xs text-muted">{t('capture.requiredWhen', { condition: field.required_when })}</span>
        )}
      </div>
      {children(id, error === undefined ? undefined : errorId)}
      {error !== undefined && (
        <p id={errorId} className="text-xs text-critical" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

type FieldInputProps = {
  id: string
  describedBy: string | undefined
  field: FormField
  value: Json | undefined
  onChange: (value: Json) => void
  link: LinkFieldState | undefined
  rawRoot: string | null
  disabled: boolean
}

function FieldInput({ id, describedBy, field, value, onChange, link, rawRoot, disabled }: FieldInputProps) {
  const t = useT()
  const language = useLanguage()
  const common = { id, disabled, 'aria-describedby': describedBy, className: inputClass }
  switch (field.widget) {
    case 'select':
      return (
        <select {...common} value={asText(value)} onChange={(event) => onChange(event.target.value)}>
          <option value="">{t('capture.noChoice')}</option>
          {(field.values ?? []).map((item) => (
            <option key={item.value} value={item.value}>
              {localize(item.label, language) || item.value}
            </option>
          ))}
          {asText(value) !== '' && !(field.values ?? []).some((item) => item.value === asText(value)) && (
            <option value={asText(value)}>{asText(value)}</option>
          )}
        </select>
      )
    case 'path':
      return <PathInput common={common} value={asText(value)} onChange={onChange} rawRoot={rawRoot} />
    case 'date':
      return <input {...common} type="date" value={asText(value)} onChange={(event) => onChange(event.target.value)} />
    case 'datetime':
      return (
        <input
          {...common}
          type="datetime-local"
          step={1}
          value={asText(value)}
          onChange={(event) => onChange(datetimeInputValue(event.target.value))}
        />
      )
    case 'number':
      return (
        <span className="flex items-center gap-2">
          <input
            {...common}
            type="number"
            step="any"
            value={typeof value === 'number' ? String(value) : ''}
            onChange={(event) => onChange(parseNumberInput(event.target.value))}
          />
          {field.unit !== null && <span className="shrink-0 text-sm text-muted">{field.unit}</span>}
        </span>
      )
    case 'tristate':
      return (
        <select
          {...common}
          value={value === true ? 'true' : value === false ? 'false' : ''}
          onChange={(event) => onChange(event.target.value === '' ? null : event.target.value === 'true')}
        >
          <option value="">{t('capture.unknown')}</option>
          <option value="true">{t('capture.yes')}</option>
          <option value="false">{t('capture.no')}</option>
        </select>
      )
    case 'note':
      return (
        <NoteSelect
          common={common}
          field={field}
          value={asText(value)}
          onChange={onChange}
          link={link}
          disabled={disabled}
        />
      )
    case 'notes':
      return (
        <NotesPicker id={id} field={field} value={asList(value)} onChange={onChange} link={link} disabled={disabled} />
      )
    case 'list':
      return (
        <ChipInput id={id} describedBy={describedBy} value={asList(value)} onChange={onChange} disabled={disabled} />
      )
    default:
      return <input {...common} type="text" value={asText(value)} onChange={(event) => onChange(event.target.value)} />
  }
}

type CommonProps = { id: string; disabled: boolean; 'aria-describedby': string | undefined; className: string }

function PathInput({
  common,
  value,
  onChange,
  rawRoot,
}: {
  common: CommonProps
  value: string
  onChange: (value: Json) => void
  rawRoot: string | null
}) {
  const t = useT()
  return (
    <span className="flex flex-col gap-1">
      <input {...common} type="text" value={value} onChange={(event) => onChange(event.target.value)} />
      {value.trim() !== '' && (
        <span className="text-xs text-muted">
          {t('capture.hostPath')}: <code className="font-mono">{hostPath(rawRoot, value.trim())}</code>
          {isAbsolutePathValue(value.trim()) && <span className="ml-2 text-warning">{t('path.absoluteWarning')}</span>}
        </span>
      )}
    </span>
  )
}

function optionLabel(item: OrderedOption, suggested: string): string {
  const { option } = item
  const parts = [option.name]
  if (option.title !== null && option.title !== '' && option.title !== option.name) parts.push(option.title)
  if (option.status !== null && option.status !== '') parts.push(option.status)
  const text = parts.join(' · ')
  return item.preferred ? `★ ${text} (${suggested})` : text
}

function OptionFilter({ field, link, disabled }: { field: FormField; link: LinkFieldState; disabled: boolean }) {
  const t = useT()
  const language = useLanguage()
  return (
    <input
      type="search"
      className={`${inputClass} py-1 text-xs`}
      aria-label={t('capture.filterOptions', { field: localize(field.label, language) })}
      value={link.query}
      disabled={disabled}
      onChange={(event) => link.onQuery(event.target.value)}
    />
  )
}

/** `note`: one choice among the link options only; a form cannot point at a missing note (06 7.1 step 3). */
function NoteSelect({
  common,
  field,
  value,
  onChange,
  link,
  disabled,
}: {
  common: CommonProps
  field: FormField
  value: string
  onChange: (value: Json) => void
  link: LinkFieldState | undefined
  disabled: boolean
}) {
  const t = useT()
  const items = link?.options === undefined ? [] : orderedOptions(link.options)
  const known = items.some((item) => item.option.name === value)
  return (
    <span className="flex flex-col gap-1">
      {link !== undefined && <OptionFilter field={field} link={link} disabled={disabled} />}
      <select {...common} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{link?.loading === true ? t('common.loading') : t('capture.noChoice')}</option>
        {items.map((item) => (
          <option key={item.option.path} value={item.option.name}>
            {optionLabel(item, t('capture.suggested'))}
          </option>
        ))}
        {value !== '' && !known && <option value={value}>{value}</option>}
      </select>
    </span>
  )
}

/** `notes`: several choices among the link options. */
function NotesPicker({
  id,
  field,
  value,
  onChange,
  link,
  disabled,
}: {
  id: string
  field: FormField
  value: string[]
  onChange: (value: Json) => void
  link: LinkFieldState | undefined
  disabled: boolean
}) {
  const t = useT()
  const items = link?.options === undefined ? [] : orderedOptions(link.options)
  const shown = new Set(items.map((item) => item.option.name))
  const extra = value.filter((name) => !shown.has(name))
  const toggle = (name: string, checked: boolean): void => {
    onChange(checked ? [...value, name] : value.filter((item) => item !== name))
  }
  return (
    <div className="flex flex-col gap-1">
      {link !== undefined && <OptionFilter field={field} link={link} disabled={disabled} />}
      <div
        id={id}
        role="group"
        className="max-h-40 overflow-auto rounded-md border border-border px-2 py-1 text-sm"
        aria-busy={link?.loading === true}
      >
        {items.length === 0 && extra.length === 0 && (
          <p className="py-1 text-xs text-muted">
            {link?.loading === true ? t('common.loading') : t('capture.noOptions')}
          </p>
        )}
        {[
          ...extra.map((name) => ({ name, label: name })),
          ...items.map((item) => ({
            name: item.option.name,
            label: optionLabel(item, t('capture.suggested')),
          })),
        ].map((item) => (
          <label key={item.name} className="flex items-center gap-2 py-0.5">
            <input
              type="checkbox"
              checked={value.includes(item.name)}
              disabled={disabled}
              onChange={(event) => toggle(item.name, event.target.checked)}
            />
            <span className="min-w-0 truncate">{item.label}</span>
          </label>
        ))}
      </div>
    </div>
  )
}

/** `list`: free text items as chips; Enter adds one. */
function ChipInput({
  id,
  describedBy,
  value,
  onChange,
  disabled,
}: {
  id: string
  describedBy: string | undefined
  value: string[]
  onChange: (value: Json) => void
  disabled: boolean
}) {
  const t = useT()
  const [draft, setDraft] = useState('')
  const add = (): void => {
    const item = draft.trim()
    if (item === '') return
    if (!value.includes(item)) onChange([...value, item])
    setDraft('')
  }
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key !== 'Enter') return
    event.preventDefault()
    add()
  }
  return (
    <div className="flex flex-col gap-1">
      {value.length > 0 && (
        <ul className="flex flex-wrap gap-1">
          {value.map((item) => (
            <li key={item} className="capture-chip">
              <span>{item}</span>
              <button
                type="button"
                className={`${iconButtonClass} size-5`}
                aria-label={t('capture.chipRemove', { value: item })}
                disabled={disabled}
                onClick={() => onChange(value.filter((other) => other !== item))}
              >
                <X size={12} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <input
        id={id}
        type="text"
        className={inputClass}
        aria-describedby={describedBy}
        placeholder={t('capture.chipPlaceholder')}
        value={draft}
        disabled={disabled}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={onKeyDown}
        onBlur={add}
      />
    </div>
  )
}
