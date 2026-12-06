// The modals opened through the UI store (06 2.7, 7). Everything but the note chooser is loaded with
// React.lazy, so the capture modals, the rollback dialog and the pending diff stay out of the entry
// chunk (06 2.1); a skeleton dialog stands in while a chunk loads.

import { useQuery } from '@tanstack/react-query'
import { FileText } from 'lucide-react'
import { Component, lazy, Suspense, type ReactNode } from 'react'
import { keys } from '@/api/keys'
import { suggestNames } from '@/api/notes'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { useT } from '@/i18n'
import { setUi, useUi, type ModalState } from '@/lib/store'
import { openVaultPath } from '@/nav'

const QuickCaptureModal = lazy(() =>
  import('@/components/capture/QuickCaptureModal').then((module) => ({ default: module.QuickCaptureModal })),
)
const WebClipModal = lazy(() =>
  import('@/components/capture/WebClipModal').then((module) => ({ default: module.WebClipModal })),
)
const BatchImportModal = lazy(() =>
  import('@/components/capture/BatchImportModal').then((module) => ({ default: module.BatchImportModal })),
)
const RollbackDialog = lazy(() =>
  import('@/components/overview/RollbackDialog').then((module) => ({ default: module.RollbackDialog })),
)
const PendingDiffDialog = lazy(() =>
  import('@/components/editor/PendingDiffDialog').then((module) => ({ default: module.PendingDiffDialog })),
)

const CHOOSER_LIMIT = 50

/** The name part of a wikilink target: without `|alias` and `#subpath`. */
export function linkName(target: string): string {
  return (target.split('|')[0] ?? '').split('#')[0]?.trim() ?? ''
}

/** The heading part of a wikilink target (`Note#Heading|alias`); null without one or for a `#^block` reference. */
export function linkHeading(target: string): string | null {
  const beforeAlias = target.split('|')[0] ?? ''
  const hash = beforeAlias.indexOf('#')
  if (hash < 0) return null
  const heading = beforeAlias.slice(hash + 1).trim()
  return heading === '' || heading.startsWith('^') ? null : heading
}

function close(): void {
  setUi({ modal: null })
}

/** Stands in for a modal whose chunk is still loading (06 6.1: a skeleton, only for that area). */
function LoadingModal() {
  const t = useT()
  return (
    <Dialog open onClose={close} title={t('common.loading')}>
      <div className="h-24 animate-pulse rounded-md bg-surface-alt" aria-hidden="true" />
    </Dialog>
  )
}

type ModalBoundaryState = { error: unknown }

/** A modal chunk that fails to load (offline, a new deployment) shows an error dialog instead of breaking the shell. */
class ModalBoundary extends Component<{ children: ReactNode }, ModalBoundaryState> {
  state: ModalBoundaryState = { error: null }

  static getDerivedStateFromError(error: unknown): ModalBoundaryState {
    return { error }
  }

  render(): ReactNode {
    if (this.state.error !== null) return <ModalLoadError error={this.state.error} />
    return this.props.children
  }
}

function ModalLoadError({ error }: { error: unknown }) {
  const t = useT()
  return (
    <Dialog open onClose={close} title={t('common.errorTitle')}>
      <ErrorPanel error={error} />
    </Dialog>
  )
}

/** A key per opened modal, so a new modal gets a fresh error boundary and state. */
function modalKey(modal: Exclude<ModalState, null>): string {
  switch (modal.kind) {
    case 'quickCapture':
      return modal.form === undefined ? 'quickCapture' : `quickCapture:${modal.form.kind}:${modal.form.id}`
    case 'rollbackPreview':
      return `rollback:${modal.batchId}`
    case 'pendingDiff':
      return `pending:${modal.pendingId}`
    case 'noteChooser':
      return `chooser:${modal.target}`
    case 'webClip':
    case 'batchImport':
      return modal.kind
  }
}

/** 06 3.2: several notes share the name; GET /api/notes/names?kind=any lists them to choose from. */
function NoteChooser({ target }: { target: string }) {
  const t = useT()
  const name = linkName(target)
  const heading = linkHeading(target)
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
                openVaultPath(hit.path, heading)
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

function ModalContent({ modal }: { modal: Exclude<ModalState, null> }) {
  switch (modal.kind) {
    case 'noteChooser':
      return <NoteChooser target={modal.target} />
    case 'quickCapture':
      return <QuickCaptureModal form={modal.form} onClose={close} />
    case 'webClip':
      return <WebClipModal onClose={close} />
    case 'batchImport':
      return <BatchImportModal onClose={close} />
    case 'rollbackPreview':
      return <RollbackDialog batchId={modal.batchId} onClose={close} />
    case 'pendingDiff':
      return <PendingDiffDialog pendingId={modal.pendingId} notificationId={modal.notificationId} onClose={close} />
  }
}

/** Renders the modal named by the UI store's `modal` state. */
export function ModalHost() {
  const modal = useUi((state) => state.modal)
  if (modal === null) return null
  return (
    <ModalBoundary key={modalKey(modal)}>
      <Suspense fallback={<LoadingModal />}>
        <ModalContent modal={modal} />
      </Suspense>
    </ModalBoundary>
  )
}
