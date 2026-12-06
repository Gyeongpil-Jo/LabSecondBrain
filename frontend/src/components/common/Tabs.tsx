import { useId, useRef, type KeyboardEvent, type ReactNode } from 'react'

export type TabItem = {
  id: string
  label: ReactNode
  /** Shown after the label, e.g. a count. */
  badge?: ReactNode
  /** A disabled tab stays visible and explains why in its tooltip. */
  disabledReason?: string | null
}

export type TabsProps = {
  /** Accessible name of the tab list. */
  label: string
  items: readonly TabItem[]
  value: string
  onChange: (id: string) => void
  /** Content of the selected tab's panel. */
  children?: ReactNode
  className?: string
  panelClassName?: string
}

/** WAI-ARIA tabs with automatic activation: arrow keys, Home and End move between enabled tabs. */
export function Tabs({ label, items, value, onChange, children, className = '', panelClassName = '' }: TabsProps) {
  const baseId = useId()
  const buttons = useRef(new Map<string, HTMLButtonElement>())
  const enabled = items.filter((item) => !item.disabledReason)

  const move = (event: KeyboardEvent<HTMLDivElement>): void => {
    const index = enabled.findIndex((item) => item.id === value)
    let next: TabItem | undefined
    if (event.key === 'ArrowRight') next = enabled[(index + 1) % enabled.length]
    else if (event.key === 'ArrowLeft') next = enabled[(index - 1 + enabled.length) % enabled.length]
    else if (event.key === 'Home') next = enabled[0]
    else if (event.key === 'End') next = enabled[enabled.length - 1]
    if (next === undefined) return
    event.preventDefault()
    onChange(next.id)
    buttons.current.get(next.id)?.focus()
  }

  const tabId = (id: string): string => `${baseId}-tab-${id}`
  const panelId = `${baseId}-panel`

  return (
    <div className={className}>
      <div role="tablist" aria-label={label} className="flex gap-1 border-b border-border" onKeyDown={move}>
        {items.map((item) => {
          const selected = item.id === value
          const disabled = Boolean(item.disabledReason)
          return (
            <button
              key={item.id}
              ref={(element) => {
                if (element === null) buttons.current.delete(item.id)
                else buttons.current.set(item.id, element)
              }}
              type="button"
              role="tab"
              id={tabId(item.id)}
              aria-selected={selected}
              aria-controls={panelId}
              aria-disabled={disabled || undefined}
              title={item.disabledReason ?? undefined}
              tabIndex={selected ? 0 : -1}
              onClick={() => {
                if (!disabled) onChange(item.id)
              }}
              className={`-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm transition-colors ${
                selected ? 'border-accent font-medium text-fg' : 'border-transparent text-muted hover:text-fg'
              } ${disabled ? 'cursor-not-allowed opacity-50' : ''}`}
            >
              {item.label}
              {item.badge !== undefined && <span className="text-xs text-muted">{item.badge}</span>}
            </button>
          )
        })}
      </div>
      <div role="tabpanel" id={panelId} aria-labelledby={tabId(value)} tabIndex={0} className={panelClassName}>
        {children}
      </div>
    </div>
  )
}
