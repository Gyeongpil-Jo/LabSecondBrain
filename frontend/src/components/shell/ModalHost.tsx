import { useQuery } from '@tanstack/react-query'
import { FileText } from 'lucide-react'
import { keys } from '@/api/keys'
import { suggestNames } from '@/api/notes'
import { BatchImportModal } from '@/components/capture/BatchImportModal'
import { QuickCaptureModal } from '@/components/capture/QuickCaptureModal'
import { WebClipModal } from '@/components/capture/WebClipModal'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { PendingDiffDialog } from '@/components/editor/PendingDiffDialog'
import { RollbackDialog } from '@/components/overview/RollbackDialog'
import { useT } from '@/i18n'
import { setUi, useUi } from '@/lib/store'
import { openVaultPath } from '@/nav'

const CHOOSER_LIMIT = 50

/** The name part of a wikilink target: without `|alias` and `#subpath`. */
export function linkName(target: string): string {
  return (target.split('|')[0] ?? '').split('#')[0]?.trim() ?? ''
}

function close(): void {
  setUi({ modal: null })
}

/** 06 3.2: several notes share the name; GET /api/notes/names?kind=any lists them to choose from. */
function NoteChooser({ target }: { target: string }) {
  const t = useT()
  const name = linkName(target)
  const params = { q: name, kind: 'any' as const, limit: CHOOSER_LIMIT }
  const names = useQuery({ queryKey: keys.noteNames(params), queryFn: ({ signal }) => suggestNames(params, signal) })
  const matches = (names.data?.items ?? []).filter((hit) => hit.name.toLowerCase() === name.toLowerCase())
  const items = matches.length > 0 ? matches : (names.data?.items ?? [])
  return (
    <Dialog
      open
      onClose={close}
      title={t('openNote.chooseTitle')}
      description={t('openNote.ambiguous', { target: name })}
    >
      {names.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {names.isError && <ErrorPanel error={names.error} onRetry={() => void names.refetch()} />}
      {names.isSuccess && items.length === 0 && <EmptyState title={t('openNote.notFound', { target: name })} />}
      <ul className="flex flex-col gap-1">
        {items.map((hit) => (
          <li key={hit.path}>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-alt"
              onClick={() => {
                close()
                openVaultPath(hit.path)
              }}
            >
              <FileText size={14} className="shrink-0 text-muted" aria-hidden="true" />
              <span className="min-w-0 truncate">{hit.name}</span>
              <span className="ml-auto min-w-0 truncate font-mono text-xs text-muted">{hit.path}</span>
            </button>
          </li>
        ))}
      </ul>
    </Dialog>
  )
}

/** Renders the modal named by the UI store's `modal` state. */
export function ModalHost() {
  const modal = useUi((state) => state.modal)
  if (modal === null) return null
  switch (modal.kind) {
    case 'noteChooser':
      return <NoteChooser target={modal.target} />
    case 'quickCapture':
      return (
        <QuickCaptureModal
          key={modal.form === undefined ? 'choose' : `${modal.form.kind}:${modal.form.id}`}
          form={modal.form}
          onClose={close}
        />
      )
    case 'webClip':
      return <WebClipModal onClose={close} />
    case 'batchImport':
      return <BatchImportModal onClose={close} />
    case 'rollbackPreview':
      return <RollbackDialog key={modal.batchId} batchId={modal.batchId} onClose={close} />
    case 'pendingDiff':
      return (
        <PendingDiffDialog
          key={modal.pendingId}
          pendingId={modal.pendingId}
          notificationId={modal.notificationId}
          onClose={close}
        />
      )
  }
}
