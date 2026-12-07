import { FileText, FolderOpen, Presentation } from 'lucide-react'
import type { Badge, StoredBadge } from '@/api/types'
import { formatSlideNumber } from '@/components/common/SlideImage'
import { useT, type Translate } from '@/i18n'

/** The visible text of a badge (06 6.7): the note title, `deck · Slide 07`, or `field: value`. */
export function badgeLabel(t: Translate, badge: Badge): string {
  switch (badge.kind) {
    case 'note':
      return badge.title || badge.name
    case 'slide':
      return t('assistant.badgeSlide', { deck: badge.deck, number: formatSlideNumber(badge.slide_number) })
    case 'raw_path':
      return t('assistant.badgeRaw', { field: badge.field, value: badge.value })
  }
}

const ICONS = { note: FileText, slide: Presentation, raw_path: FolderOpen } as const

export type CitationBadgeProps = {
  badge: StoredBadge
  /** The cited passage, shown as a plain-text tooltip (04 3.4). */
  citedText: string
  onOpen: (badge: Badge) => void
}

const CHIP = 'inline-flex max-w-64 items-center gap-1 rounded-full border px-2 py-0.5 text-xs'

/** A citation badge; it opens the citation drawer. A badge of a note that left the index is an inert chip. */
export function CitationBadge({ badge, citedText, onOpen }: CitationBadgeProps) {
  const t = useT()
  const Icon = ICONS[badge.kind]
  if (badge.missing === true) {
    return (
      <span className={`${CHIP} border-dashed border-border text-muted`} title={citedText} data-missing="true">
        <Icon size={12} aria-hidden="true" />
        <span className="truncate line-through">{badgeLabel(t, badge)}</span>
        <span>· {t('assistant.deletedNote')}</span>
      </span>
    )
  }
  return (
    <button
      type="button"
      className={`${CHIP} border-border bg-surface-alt text-fg hover:border-accent hover:text-accent`}
      title={citedText}
      onClick={() => onOpen(badge)}
    >
      <Icon size={12} aria-hidden="true" />
      <span className="truncate">{badgeLabel(t, badge)}</span>
    </button>
  )
}
