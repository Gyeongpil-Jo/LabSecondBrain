import { useQuery } from '@tanstack/react-query'
import { ExternalLink } from 'lucide-react'
import { Suspense } from 'react'
import { keys } from '@/api/keys'
import { getNote } from '@/api/notes'
import type { Badge } from '@/api/types'
import { badgeLabel } from '@/components/assistant/CitationBadge'
import { MarkdownPreview } from '@/components/assistant/preview'
import { sliceSlideSection } from '@/components/assistant/text'
import { Drawer } from '@/components/common/Drawer'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { PathText } from '@/components/common/PathText'
import { SlideImage } from '@/components/common/SlideImage'
import { buttonClass } from '@/components/common/styles'
import { useCapabilities } from '@/components/shell/useShellData'
import { useT } from '@/i18n'
import { openNote, openNoteByName } from '@/nav'

export type CitationDrawerProps = {
  /** The badge (or resolved answer link, as a note badge) to show; null keeps the drawer closed. */
  badge: Badge | null
  onClose: () => void
}

/** The right-hand drawer of 06 6.7: a cited note, slide or raw data path. */
export function CitationDrawer({ badge, onClose }: CitationDrawerProps) {
  const t = useT()
  const title =
    badge?.kind === 'slide'
      ? t('assistant.drawerSlide')
      : badge?.kind === 'raw_path'
        ? t('assistant.drawerRaw')
        : t('assistant.drawerNote')
  return (
    <Drawer open={badge !== null} onClose={onClose} title={title} width="lg">
      {badge?.kind === 'note' && <NoteCitation badge={badge} onClose={onClose} />}
      {badge?.kind === 'slide' && <SlideCitation badge={badge} onClose={onClose} />}
      {badge?.kind === 'raw_path' && <RawPathCitation badge={badge} />}
    </Drawer>
  )
}

function useNoteFile(path: string) {
  return useQuery({ queryKey: keys.noteFile(path), queryFn: ({ signal }) => getNote(path, signal) })
}

function Skeleton() {
  return <div className="h-32 animate-pulse rounded-md bg-surface-alt" aria-busy="true" />
}

function NoteCitation({ badge, onClose }: { badge: Extract<Badge, { kind: 'note' }>; onClose: () => void }) {
  const t = useT()
  const note = useNoteFile(badge.path)
  return (
    <div className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 flex-1 text-lg font-semibold">{badgeLabel(t, badge)}</h3>
        <button
          type="button"
          className={buttonClass.secondary}
          onClick={() => {
            openNote(badge.path)
            onClose()
          }}
        >
          <ExternalLink size={14} aria-hidden="true" />
          {t('assistant.openInWorkspace')}
        </button>
      </div>
      <p className="font-mono text-xs text-muted">{badge.path}</p>
      {note.isPending ? (
        <Skeleton />
      ) : note.isError ? (
        <ErrorPanel error={note.error} onRetry={() => void note.refetch()} />
      ) : note.data.text === null ? (
        <p className="text-sm text-muted">{t('assistant.noteUnreadable')}</p>
      ) : (
        <Suspense fallback={<Skeleton />}>
          <MarkdownPreview
            source={note.data.text}
            variant="note"
            onOpenNote={(target, subpath) => void openNoteByName(target, badge.path, subpath)}
          />
        </Suspense>
      )}
    </div>
  )
}

function SlideCitation({ badge, onClose }: { badge: Extract<Badge, { kind: 'slide' }>; onClose: () => void }) {
  const t = useT()
  const note = useNoteFile(badge.path)
  const section =
    note.data?.text === null || note.data === undefined ? null : sliceSlideSection(note.data.text, badge.slide_number)
  return (
    <div className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 flex-1 text-lg font-semibold">{badgeLabel(t, badge)}</h3>
        <button
          type="button"
          className={buttonClass.secondary}
          onClick={() => {
            openNote(badge.path)
            onClose()
          }}
        >
          <ExternalLink size={14} aria-hidden="true" />
          {t('assistant.openImportNote')}
        </button>
      </div>
      <SlideImage path={badge.image_path} slideNumber={badge.slide_number} />
      {note.isPending ? (
        <Skeleton />
      ) : note.isError ? (
        <ErrorPanel error={note.error} onRetry={() => void note.refetch()} />
      ) : section === null ? (
        <p className="text-sm text-muted">{t('assistant.slideSectionMissing')}</p>
      ) : (
        <pre className="rounded-md bg-surface-alt p-3 text-sm whitespace-pre-wrap" data-testid="slide-section">
          {section}
        </pre>
      )}
    </div>
  )
}

function RawPathCitation({ badge }: { badge: Extract<Badge, { kind: 'raw_path' }> }) {
  const t = useT()
  const root = useCapabilities().data?.roots.raw.host_display ?? null
  const name = badge.path.slice(badge.path.lastIndexOf('/') + 1).replace(/\.md$/i, '')
  return (
    <div className="flex flex-col gap-3 p-4">
      <p className="text-xs font-medium text-muted">{badge.field}</p>
      <PathText value={badge.value} root={root} warnAbsolute />
      <p className="text-sm text-muted">{t('assistant.rawPathHint')}</p>
      <p className="text-sm">
        <span className="text-muted">{t('assistant.citedIn')}: </span>
        <NoteLink name={name} path={badge.path} />
      </p>
    </div>
  )
}
