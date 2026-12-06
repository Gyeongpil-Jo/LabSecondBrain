import { useQuery } from '@tanstack/react-query'
import { useId, useState, type KeyboardEvent } from 'react'
import { keys } from '@/api/keys'
import { suggestNames } from '@/api/notes'
import type { NameHit, NameParams } from '@/api/types'
import { inputClass } from '@/components/common/styles'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { useT } from '@/i18n'

/** 06 2.7: name suggestions wait 150 ms after typing. */
export const NAME_SUGGEST_DELAY_MS = 150
const SUGGEST_LIMIT = 20

/**
 * The value inserted for a suggestion: the name when it is unique, otherwise
 * the vault path without its `.md` extension (05 3.2, `unique: false`).
 */
export function suggestionValue(hit: NameHit): string {
  if (hit.unique) return hit.name
  return hit.ext === '.md' || hit.ext === 'md' ? hit.path.replace(/\.md$/i, '') : hit.path
}

export type NoteComboboxProps = {
  /** The note name (without [[ ]]). */
  value: string
  onChange: (value: string) => void
  /** Accessible label of the input. */
  label: string
  /** Restrict suggestions to these note types (a field's link_to). Omit for any type. */
  types?: readonly string[]
  kind?: NameParams['kind']
  /** Show each suggestion's type (for link_to: any). */
  showType?: boolean
  placeholder?: string
  disabled?: boolean
  /** Called with the chosen suggestion in addition to onChange. */
  onSelect?: (hit: NameHit) => void
  id?: string
  className?: string
}

/**
 * Note-name input with suggestions from GET /api/notes/names (ARIA combobox).
 * Names that match no note are accepted, as in Obsidian, with a hint.
 */
export function NoteCombobox({
  value,
  onChange,
  label,
  types,
  kind,
  showType = false,
  placeholder,
  disabled = false,
  onSelect,
  id,
  className = '',
}: NoteComboboxProps) {
  const t = useT()
  const generatedId = useId()
  const inputId = id ?? `${generatedId}-input`
  const listId = `${generatedId}-list`
  const hintId = `${generatedId}-hint`
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const query = useDebouncedValue(value.trim(), NAME_SUGGEST_DELAY_MS)
  const params: NameParams = {
    q: query,
    types: types === undefined || types.length === 0 ? undefined : [...types],
    kind,
    limit: SUGGEST_LIMIT,
  }
  const suggestions = useQuery({
    queryKey: keys.noteNames(params),
    queryFn: ({ signal }) => suggestNames(params, signal),
    enabled: query !== '' && !disabled,
  })
  const hits = suggestions.data?.items ?? []
  const showList = open && query !== '' && !disabled
  const exact = hits.some((hit) => hit.name.toLowerCase() === value.trim().toLowerCase())
  const missing = value.trim() !== '' && query === value.trim() && suggestions.isSuccess && !exact

  const choose = (hit: NameHit): void => {
    onChange(suggestionValue(hit))
    onSelect?.(hit)
    setOpen(false)
    setActive(-1)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setOpen(true)
      setActive((index) => Math.min(index + 1, hits.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((index) => Math.max(index - 1, 0))
    } else if (event.key === 'Enter' && showList && active >= 0) {
      const hit = hits[active]
      if (hit !== undefined) {
        event.preventDefault()
        choose(hit)
      }
    } else if (event.key === 'Escape' && showList) {
      event.preventDefault()
      event.stopPropagation()
      setOpen(false)
    }
  }

  return (
    <div className={`relative ${className}`}>
      <input
        id={inputId}
        type="text"
        role="combobox"
        aria-label={label}
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && active >= 0 ? `${listId}-${active}` : undefined}
        aria-describedby={missing ? hintId : undefined}
        autoComplete="off"
        className={inputClass}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        onChange={(event) => {
          onChange(event.target.value)
          setOpen(true)
          setActive(-1)
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
      />
      {showList && (
        <ul
          id={listId}
          role="listbox"
          aria-label={label}
          className="absolute z-30 mt-1 max-h-64 w-full overflow-auto rounded-md border border-border bg-surface py-1 text-sm shadow-md"
        >
          {suggestions.isPending && <li className="px-3 py-1.5 text-muted">{t('combobox.searching')}</li>}
          {suggestions.isSuccess && hits.length === 0 && (
            <li className="px-3 py-1.5 text-muted">{t('combobox.noResults')}</li>
          )}
          {hits.map((hit, index) => (
            <li
              key={hit.path}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              className={`flex cursor-pointer items-baseline gap-2 px-3 py-1.5 ${index === active ? 'bg-surface-alt' : ''}`}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(hit)}
            >
              <span className="min-w-0 truncate text-fg">{hit.name}</span>
              {showType && hit.type !== null && <span className="text-xs text-muted">{hit.type}</span>}
              {!hit.unique && <span className="min-w-0 truncate text-xs text-muted">{hit.path}</span>}
            </li>
          ))}
        </ul>
      )}
      {missing && (
        <p id={hintId} className="mt-1 text-xs text-muted">
          {t('combobox.missing')}
        </p>
      )}
    </div>
  )
}
