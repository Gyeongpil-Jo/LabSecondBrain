// The status badge of a lineage note (06 8.1). Kept apart from EntityNode so the detail panel can
// use it without pulling React Flow into the page chunk (06 2.1).

import type { CanvasPresetColor } from '@/api/types'
import { useT } from '@/i18n'

/** Badge colour per JSON Canvas preset (06 2.5); full class names so Tailwind sees them. */
const BADGE_CLASS: Readonly<Record<CanvasPresetColor, string>> = {
  '1': 'border-canvas-1 bg-canvas-1/15',
  '2': 'border-canvas-2 bg-canvas-2/15',
  '3': 'border-canvas-3 bg-canvas-3/15',
  '4': 'border-canvas-4 bg-canvas-4/15',
  '5': 'border-canvas-5 bg-canvas-5/15',
  '6': 'border-canvas-6 bg-canvas-6/15',
}
const NEUTRAL_BADGE = 'border-border bg-surface-alt text-muted'

export function StatusBadge({ status, color }: { status: string | null; color: CanvasPresetColor | null }) {
  const t = useT()
  if (status === null || status === '') {
    return <span className="text-xs text-muted">{t('lineage.statusNone')}</span>
  }
  return (
    <span
      data-testid="status-badge"
      data-color={color ?? 'neutral'}
      className={`truncate rounded border px-1.5 py-0.5 text-xs text-fg ${color === null ? NEUTRAL_BADGE : BADGE_CLASS[color]}`}
    >
      {status}
    </span>
  )
}
