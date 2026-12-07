// The one status badge of the app: lineage nodes and detail, Tables cells and drawers, Workspace link
// lists (06 2.5, 8.1, 9.2). Its colour is a JSON Canvas preset ("1"–"6", the --canvas-color-N
// variables); any other value draws the neutral badge. No React Flow import, so every chunk can use it.

import type { CanvasPresetColor } from '@/api/types'

const PRESET_COLORS: readonly CanvasPresetColor[] = ['1', '2', '3', '4', '5', '6']

/** Badge and dot classes per preset; full class names so Tailwind sees them. */
const BADGE_CLASS: Readonly<Record<CanvasPresetColor, string>> = {
  '1': 'border-canvas-1 bg-canvas-1/15',
  '2': 'border-canvas-2 bg-canvas-2/15',
  '3': 'border-canvas-3 bg-canvas-3/15',
  '4': 'border-canvas-4 bg-canvas-4/15',
  '5': 'border-canvas-5 bg-canvas-5/15',
  '6': 'border-canvas-6 bg-canvas-6/15',
}
const DOT_CLASS: Readonly<Record<CanvasPresetColor, string>> = {
  '1': 'bg-canvas-1',
  '2': 'bg-canvas-2',
  '3': 'bg-canvas-3',
  '4': 'bg-canvas-4',
  '5': 'bg-canvas-5',
  '6': 'bg-canvas-6',
}
const NEUTRAL_BADGE = 'border-border bg-surface-alt'
const NEUTRAL_DOT = 'bg-muted'
const BADGE_BASE = 'inline-block max-w-full truncate rounded-full border px-2 align-middle text-xs leading-5 text-fg'
const DOT_BASE = 'mr-1 inline-block size-2 rounded-full align-middle'

/** The preset a colour value names, or null for anything else (null, "#RRGGBB", unknown text). */
export function presetColor(color: string | null | undefined): CanvasPresetColor | null {
  return PRESET_COLORS.find((preset) => preset === color) ?? null
}

export type StatusBadgeProps = {
  status: string | null | undefined
  /** A JSON Canvas preset "1"–"6"; other values and null draw the neutral badge. */
  color?: string | null
  /** Drawn as muted text when the status is empty; without it an empty status draws nothing. */
  emptyLabel?: string
  className?: string
}

export function StatusBadge({ status, color, emptyLabel, className }: StatusBadgeProps) {
  if (status === null || status === undefined || status === '') {
    return emptyLabel === undefined ? null : <span className="text-xs text-muted">{emptyLabel}</span>
  }
  const preset = presetColor(color)
  const classes = [BADGE_BASE, preset === null ? NEUTRAL_BADGE : BADGE_CLASS[preset], className]
    .filter(Boolean)
    .join(' ')
  return (
    <span data-testid="status-badge" data-color={preset ?? undefined} className={classes}>
      <span aria-hidden="true" className={`${DOT_BASE} ${preset === null ? NEUTRAL_DOT : DOT_CLASS[preset]}`} />
      {status}
    </span>
  )
}
