// Properties panel (06 5.3). Every committed value is a one-key PATCH with
// If-Match; the server's line patcher rewrites the frontmatter (02 2.3), and
// the note is read again so the text editor shows the patched file.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock, Plus, Trash2, TriangleAlert, X } from 'lucide-react'
import { useId, useRef, useState, type FocusEvent, type KeyboardEvent, type ReactNode } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getNote, patchProperties } from '@/api/notes'
import { getProfile } from '@/api/profiles'
import type { FieldDef, NoteDoc, PropertiesPatch, PropertiesPatchResult, Property, PropertyValue } from '@/api/types'
import { NoteCombobox, suggestionValue } from '@/components/common/NoteCombobox'
import { PathText } from '@/components/common/PathText'
import { buttonClass, iconButtonClass, inputClass } from '@/components/common/styles'
import { rememberOwnWrite } from '@/components/editor/ownWrites'
import {
  ADDABLE_TYPES,
  STATUS_COLOR_CLASS,
  datetimeInputValue,
  emptyValueFor,
  enumOptions,
  linkTarget,
  numberValue,
  readStatusColors,
  rowType,
  toLinkValue,
  type AddableType,
} from '@/components/editor/propertyValues'
import { useCapabilities } from '@/components/shell/useShellData'
import { codeMessage, errorMessage, localize, useLanguage, useT } from '@/i18n'

export type PropertiesEditorProps = {
  doc: NoteDoc
  /** Why the panel cannot be edited now (unsaved text, read-only vault); null or undefined when it can. */
  readOnlyReason?: string | null
  /** "원문에서 고치기": move the text editor's cursor to the key's line. */
  onRevealKey?: (key: string) => void
  className?: string
}

type Commit = (patch: PropertiesPatch) => Promise<void>

/** Issues that only the source text can fix (02 2.2). */
const SOURCE_ONLY_ISSUES = new Set(['nested', 'multiline', 'unquoted_wikilink'])
const LOCKED_OWNERS = new Set(['plugin', 'system'])
/** The panel's mutation: one PATCH, then a fresh read of the note for the text editor. */
function usePropertiesPatch(doc: NoteDoc): Commit {
  const client = useQueryClient()
  const { path, sha256 } = doc
  const mutation = useMutation({
    mutationKey: keys.noteFile(path),
    mutationFn: async (patch: PropertiesPatch) => {
      const result = await patchProperties(path, patch, sha256)
      rememberOwnWrite(path, result.sha256)
      let fresh: NoteDoc | null = null
      try {
        fresh = await getNote(path)
      } catch {
        fresh = null
      }
      return { result, fresh }
    },
    onSuccess: ({ result, fresh }: { result: PropertiesPatchResult; fresh: NoteDoc | null }) => {
      if (fresh !== null && fresh.sha256 === result.sha256) {
        client.setQueryData(keys.noteFile(path), fresh)
      } else {
        client.setQueryData<NoteDoc>(keys.noteFile(path), (old) =>
          old === undefined
            ? old
            : {
                ...old,
                sha256: result.sha256,
                mtime: result.mtime,
                fm_state: result.fm_state,
                fm_error: result.fm_error,
                properties: result.properties,
              },
        )
        void client.invalidateQueries({ queryKey: keys.noteFile(path) })
      }
      // Own writes are skipped by vault.changed (06 2.3): refresh this note's links here.
      void client.invalidateQueries({ queryKey: keys.links(path) })
    },
    onError: (error) => {
      if (isApiError(error) && error.code === 'write_conflict') {
        void client.invalidateQueries({ queryKey: keys.noteFile(path) })
      }
    },
  })
  return async (patch) => {
    await mutation.mutateAsync(patch)
  }
}

export function PropertiesEditor({ doc, readOnlyReason = null, onRevealKey, className = '' }: PropertiesEditorProps) {
  const t = useT()
  const language = useLanguage()
  const commit = usePropertiesPatch(doc)
  const entity = doc.entity
  const fields = entity?.fields ?? []
  const fieldsByKey = new Map(fields.map((field) => [field.key, field]))
  const hasStatus = fields.some((field) => field.key === 'status')
  const profile = useQuery({
    queryKey: keys.profile(entity?.profile_id ?? ''),
    queryFn: ({ signal }) => getProfile(entity?.profile_id ?? '', signal),
    enabled: entity !== null && hasStatus,
  })
  const statusColors = entity === null ? {} : readStatusColors(profile.data?.profile, entity.type)
  const rawRoot = useCapabilities().data?.roots.raw.host_display ?? null
  const readOnly = readOnlyReason !== null

  if (doc.fm_state === 'error') {
    return (
      <section className={`lsb-properties ${className}`} aria-label={t('editor.properties')}>
        <p role="alert" className="flex items-start gap-1.5 text-sm text-critical">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            {t('editor.fmErrorPanel', {
              reason: doc.fm_error === null ? '' : codeMessage(language, 'error', doc.fm_error),
            })}
          </span>
        </p>
      </section>
    )
  }

  const present = new Set(doc.properties.map((property) => property.key))
  const addable = fields.filter((field) => !present.has(field.key))
  const shared = { readOnly, commit, onRevealKey, statusColors, rawRoot }

  return (
    <section className={`lsb-properties flex flex-col gap-2 ${className}`} aria-label={t('editor.properties')}>
      {readOnlyReason !== null && (
        <p className="rounded-md border border-border bg-surface-alt px-2 py-1 text-xs text-muted" role="note">
          {readOnlyReason}
        </p>
      )}
      {doc.properties.length === 0 && <p className="text-sm text-muted">{t('editor.noProperties')}</p>}
      <dl className="grid grid-cols-[minmax(6rem,10rem)_1fr] items-start gap-x-3 gap-y-1.5">
        {doc.properties.map((property) => (
          <PropertyRow
            key={`${property.key}:${property.raw}`}
            property={property}
            field={fieldsByKey.get(property.key)}
            {...shared}
          />
        ))}
      </dl>
      {addable.length > 0 && (
        <>
          <h4 className="mt-2 text-xs font-medium tracking-wide text-muted uppercase">{t('editor.addableFields')}</h4>
          <dl className="grid grid-cols-[minmax(6rem,10rem)_1fr] items-start gap-x-3 gap-y-1.5">
            {addable.map((field) => (
              <PropertyRow key={field.key} property={undefined} field={field} {...shared} />
            ))}
          </dl>
        </>
      )}
      {!readOnly && <AddProperty commit={commit} existing={present} />}
    </section>
  )
}

type RowProps = {
  property: Property | undefined
  field: FieldDef | undefined
  readOnly: boolean
  commit: Commit
  onRevealKey?: (key: string) => void
  statusColors: Record<string, string>
  rawRoot: string | null
}

function PropertyRow({ property, field, readOnly, commit, onRevealKey, statusColors, rawRoot }: RowProps) {
  const t = useT()
  const language = useLanguage()
  const [error, setError] = useState<string | null>(null)
  const key = property?.key ?? field?.key ?? ''
  const type = rowType(property, field)
  const label = field === undefined ? key : localize(field.label, language) || key
  const issue = property?.issue ?? null
  const locked = field !== undefined && LOCKED_OWNERS.has(field.owner)
  const sourceOnly = issue !== null && SOURCE_ONLY_ISSUES.has(issue)

  const send = async (patch: PropertiesPatch): Promise<void> => {
    setError(null)
    try {
      await commit(patch)
    } catch (caught) {
      setError(errorMessage(language, caught))
    }
  }
  const setValue = (value: PropertyValue): void => {
    void send({ set: [{ key, value, type }], remove: [] })
  }

  let body: ReactNode
  if (locked) {
    body = (
      <span className="flex items-center gap-1.5 text-sm text-fg" title={t('editor.lockedField')}>
        <Lock size={12} className="shrink-0 text-muted" aria-label={t('editor.lockedField')} />
        <span className="font-mono text-xs break-all">{property?.raw ?? ''}</span>
      </span>
    )
  } else if (sourceOnly || type === 'unsupported') {
    body = (
      <span className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs break-all text-muted">{property?.raw ?? ''}</span>
        {sourceOnly && (
          <button type="button" className={buttonClass.ghost} onClick={() => onRevealKey?.(key)}>
            {t('editor.fixInSource')}
          </button>
        )}
      </span>
    )
  } else {
    body = (
      <ValueInput
        label={label}
        type={type}
        property={property}
        field={field}
        disabled={readOnly}
        statusColors={key === 'status' ? statusColors : null}
        onCommit={setValue}
        onInvalid={setError}
      />
    )
  }

  return (
    <>
      <dt className="truncate pt-1.5 text-sm text-muted" title={key}>
        {label}
      </dt>
      <dd className="flex min-w-0 flex-col gap-1" data-property={key}>
        <div className="flex min-w-0 items-start gap-1">
          <div className="min-w-0 flex-1">{body}</div>
          {property !== undefined && !locked && !sourceOnly && !readOnly && (
            <button
              type="button"
              className={iconButtonClass}
              aria-label={t('editor.removeProperty', { key })}
              title={t('editor.removeProperty', { key })}
              onClick={() => void send({ set: [], remove: [key] })}
            >
              <Trash2 size={14} aria-hidden="true" />
            </button>
          )}
        </div>
        {issue === 'type_mismatch' && (
          <p className="text-xs text-warning">{t('editor.typeMismatch', { raw: property?.raw ?? '' })}</p>
        )}
        {issue === 'uncertain' && <p className="text-xs font-medium text-warning">{t('editor.uncertain')}</p>}
        {sourceOnly && <p className="text-xs text-muted">{t('editor.sourceOnly')}</p>}
        {type === 'path' && typeof property?.value === 'string' && property.value !== '' && (
          <PathText value={property.value} root={rawRoot} warnAbsolute className="text-xs" />
        )}
        {error !== null && (
          <p role="alert" className="text-xs text-critical">
            {error}
          </p>
        )}
      </dd>
    </>
  )
}

type ValueInputProps = {
  label: string
  type: Property['type']
  property: Property | undefined
  field: FieldDef | undefined
  disabled: boolean
  statusColors: Record<string, string> | null
  onCommit: (value: PropertyValue) => void
  onInvalid: (message: string) => void
}

/** The text an input starts with: empty for `⟦?⟧` (06 5.3) and for values of another shape. */
function initialText(property: Property | undefined): string {
  if (property === undefined || property.issue === 'uncertain') return ''
  const { value } = property
  if (property.issue === 'type_mismatch') return typeof value === 'string' ? value : property.raw
  if (typeof value === 'string') return value
  if (typeof value === 'number') return String(value)
  return ''
}

function onEnterBlur(event: KeyboardEvent<HTMLInputElement>): void {
  if (event.key === 'Enter') {
    event.preventDefault()
    event.currentTarget.blur()
  }
}

function ValueInput(props: ValueInputProps) {
  const { type } = props
  switch (type) {
    case 'bool':
      return <BoolInput {...props} />
    case 'enum':
      return <EnumInput {...props} />
    case 'link':
      return <LinkInput {...props} />
    case 'link_list':
      return <LinkListInput {...props} />
    case 'list':
      return <ListInput {...props} />
    default:
      return <TextLikeInput {...props} />
  }
}

function TextLikeInput({ label, type, property, field, disabled, onCommit, onInvalid }: ValueInputProps) {
  const t = useT()
  const initial = initialText(property)
  const [text, setText] = useState(initial)
  const commit = (): void => {
    if (text === initial) return
    if (type === 'number') {
      const value = numberValue(text)
      if (value === undefined) {
        onInvalid(t('editor.notANumber'))
        return
      }
      onCommit(value)
    } else if (type === 'datetime') {
      onCommit(datetimeInputValue(text))
    } else if (type === 'date') {
      onCommit(text === '' ? null : text)
    } else {
      onCommit(text)
    }
  }
  // A value of another shape (type_mismatch) stays visible in a plain text input.
  const inputType =
    property?.issue === 'type_mismatch'
      ? 'text'
      : type === 'date'
        ? 'date'
        : type === 'datetime'
          ? 'datetime-local'
          : 'text'
  return (
    <span className="flex items-center gap-1.5">
      <input
        type={inputType}
        step={type === 'datetime' ? 1 : undefined}
        inputMode={type === 'number' ? 'decimal' : undefined}
        aria-label={label}
        className={inputClass}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={onEnterBlur}
      />
      {type === 'number' && field?.unit !== null && field?.unit !== undefined && (
        <span className="shrink-0 text-xs text-muted">{field.unit}</span>
      )}
    </span>
  )
}

function BoolInput({ label, property, disabled, onCommit }: ValueInputProps) {
  const t = useT()
  const value = property?.issue === 'uncertain' ? null : property?.value
  const current = value === true ? 'true' : value === false ? 'false' : ''
  return (
    <select
      aria-label={label}
      className={inputClass}
      value={current}
      disabled={disabled}
      onChange={(event) => {
        const next = event.target.value
        onCommit(next === 'true' ? true : next === 'false' ? false : null)
      }}
    >
      <option value="">{t('editor.boolUnset')}</option>
      <option value="true">{t('editor.boolYes')}</option>
      <option value="false">{t('editor.boolNo')}</option>
    </select>
  )
}

function EnumInput({ label, property, field, disabled, statusColors, onCommit }: ValueInputProps) {
  const t = useT()
  const language = useLanguage()
  const options = enumOptions(field, language)
  const current = property?.issue === 'uncertain' ? '' : typeof property?.value === 'string' ? property.value : ''
  const unknown = current !== '' && !options.some((option) => option.value === current)
  const color = statusColors === null ? undefined : statusColors[current]
  return (
    <span className="flex flex-col gap-1">
      <span className="flex items-center gap-1.5">
        {statusColors !== null && (
          <span
            className={`size-2.5 shrink-0 rounded-full ${color === undefined ? 'bg-border' : STATUS_COLOR_CLASS[color]}`}
            aria-hidden="true"
            data-status-color={color ?? ''}
          />
        )}
        <select
          aria-label={label}
          className={inputClass}
          value={current}
          disabled={disabled}
          onChange={(event) => onCommit(event.target.value)}
        >
          <option value="">{t('editor.enumEmpty')}</option>
          {unknown && <option value={current}>{current}</option>}
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {statusColors !== null && statusColors[option.value] !== undefined ? '● ' : ''}
              {option.label}
            </option>
          ))}
        </select>
      </span>
      {unknown && <span className="text-xs text-warning">{t('editor.enumUnknown', { value: current })}</span>}
    </span>
  )
}

function linkTypes(field: FieldDef | undefined): { types: string[] | undefined; showType: boolean } {
  const linkTo = field?.link_to
  if (linkTo === 'any') return { types: undefined, showType: true }
  return { types: linkTo ?? undefined, showType: linkTo === null || linkTo === undefined }
}

function leavesContainer(event: FocusEvent<HTMLElement>): boolean {
  const next = event.relatedTarget
  return !(next instanceof Node && event.currentTarget.contains(next))
}

function LinkInput({ label, property, field, disabled, onCommit }: ValueInputProps) {
  const initial = property?.issue === 'uncertain' ? '' : linkTarget(property?.value)
  const [name, setName] = useState(initial)
  // Selecting a suggestion commits at once; the blur that may follow must not send it again.
  const lastSent = useRef(initial)
  const { types, showType } = linkTypes(field)
  const commit = (value: string): void => {
    if (value.trim() === lastSent.current.trim()) return
    lastSent.current = value
    onCommit(toLinkValue(value))
  }
  return (
    <div onBlur={(event) => leavesContainer(event) && commit(name)}>
      <NoteCombobox
        label={label}
        value={name}
        onChange={setName}
        onSelect={(hit) => commit(suggestionValue(hit))}
        types={types}
        showType={showType}
        disabled={disabled}
      />
    </div>
  )
}

function Chips({
  items,
  disabled,
  removeLabel,
  onRemove,
}: {
  items: string[]
  disabled: boolean
  removeLabel: (item: string) => string
  onRemove: (index: number) => void
}) {
  if (items.length === 0) return null
  return (
    <ul className="flex flex-wrap gap-1">
      {items.map((item, index) => (
        <li
          key={`${index}:${item}`}
          className="inline-flex items-center gap-1 rounded-full border border-border bg-surface-alt px-2 py-0.5 text-xs"
        >
          <span className="break-all">{item}</span>
          {!disabled && (
            <button
              type="button"
              className="text-muted hover:text-fg"
              aria-label={removeLabel(item)}
              onClick={() => onRemove(index)}
            >
              <X size={12} aria-hidden="true" />
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}

function arrayOf(property: Property | undefined): PropertyValue[] {
  if (property === undefined || property.issue === 'uncertain') return []
  return Array.isArray(property.value) ? property.value : []
}

function LinkListInput({ label, property, field, disabled, onCommit }: ValueInputProps) {
  const t = useT()
  const items = arrayOf(property).map((item) => linkTarget(item))
  const [name, setName] = useState('')
  const { types, showType } = linkTypes(field)
  const send = (names: string[]): void => {
    onCommit(names.map((item) => toLinkValue(item)).filter((item): item is string => item !== null))
  }
  const add = (value: string): void => {
    if (value.trim() === '') return
    setName('')
    send([...items, value])
  }
  return (
    <div className="flex flex-col gap-1">
      <Chips
        items={items}
        disabled={disabled}
        removeLabel={(item) => t('editor.removeItem', { item })}
        onRemove={(index) => send(items.filter((_item, i) => i !== index))}
      />
      {!disabled && (
        <div
          onKeyDown={(event) => {
            if (event.key === 'Enter' && name.trim() !== '' && !event.defaultPrevented) {
              event.preventDefault()
              add(name)
            }
          }}
        >
          <NoteCombobox
            label={t('editor.addLink', { field: label })}
            value={name}
            onChange={setName}
            onSelect={(hit) => add(suggestionValue(hit))}
            types={types}
            showType={showType}
          />
        </div>
      )}
    </div>
  )
}

function ListInput({ label, property, disabled, onCommit }: ValueInputProps) {
  const t = useT()
  const items = arrayOf(property).map((item) => (item === null ? '' : String(item)))
  const [text, setText] = useState('')
  const add = (): void => {
    const value = text.trim()
    if (value === '') return
    setText('')
    onCommit([...items, value])
  }
  return (
    <div className="flex flex-col gap-1">
      <Chips
        items={items}
        disabled={disabled}
        removeLabel={(item) => t('editor.removeItem', { item })}
        onRemove={(index) => onCommit(items.filter((_item, i) => i !== index))}
      />
      {!disabled && (
        <input
          type="text"
          aria-label={t('editor.addItem', { field: label })}
          placeholder={t('editor.addItemPlaceholder')}
          className={inputClass}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              add()
            }
          }}
          onBlur={add}
        />
      )}
    </div>
  )
}

function AddProperty({ commit, existing }: { commit: Commit; existing: ReadonlySet<string> }) {
  const t = useT()
  const language = useLanguage()
  const id = useId()
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState('')
  const [type, setType] = useState<AddableType>('text')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  if (!open) {
    return (
      <button type="button" className={`${buttonClass.ghost} self-start`} onClick={() => setOpen(true)}>
        <Plus size={14} aria-hidden="true" />
        {t('editor.addProperty')}
      </button>
    )
  }
  const trimmed = key.trim()
  const submit = async (): Promise<void> => {
    if (trimmed === '') return
    if (existing.has(trimmed)) {
      setError(t('editor.propertyExists', { key: trimmed }))
      return
    }
    setBusy(true)
    setError(null)
    try {
      await commit({ set: [{ key: trimmed, value: emptyValueFor(type), type }], remove: [] })
      setKey('')
      setOpen(false)
    } catch (caught) {
      setError(errorMessage(language, caught))
    } finally {
      setBusy(false)
    }
  }
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      <label className="flex flex-col gap-1 text-xs text-muted" htmlFor={`${id}-key`}>
        {t('editor.newKey')}
        <input
          id={`${id}-key`}
          className={inputClass}
          value={key}
          onChange={(event) => setKey(event.target.value)}
          autoComplete="off"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted" htmlFor={`${id}-type`}>
        {t('editor.newType')}
        <select
          id={`${id}-type`}
          className={inputClass}
          value={type}
          onChange={(event) => setType(event.target.value as AddableType)}
        >
          {ADDABLE_TYPES.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className={buttonClass.secondary} disabled={busy || trimmed === ''}>
        {t('editor.add')}
      </button>
      <button type="button" className={buttonClass.ghost} onClick={() => setOpen(false)}>
        {t('common.cancel')}
      </button>
      {error !== null && (
        <p role="alert" className="w-full text-xs text-critical">
          {error}
        </p>
      )}
    </form>
  )
}
