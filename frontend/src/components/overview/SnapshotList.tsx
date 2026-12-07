import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { keys } from '@/api/keys'
import { getSnapshotDiff, getSnapshotFiles, listSnapshots } from '@/api/git'
import type { SnapshotInfo, SnapshotKind } from '@/api/types'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { useLanguage, useT, type Language, type PlainMessageKey } from '@/i18n'
import { setUi } from '@/lib/store'

/** 06 6.3: the Overview shows the last 20 snapshots. */
export const SNAPSHOT_LIMIT = 20

const KIND_KEYS: Readonly<Record<SnapshotKind, PlainMessageKey>> = {
  'agent-snapshot': 'overview.kindAgentSnapshot',
  agent: 'overview.kindAgent',
  human: 'overview.kindHuman',
  rollback: 'overview.kindRollback',
  other: 'overview.kindOther',
}

/** Only agent batches that are not rolled back yet get the button (06 6.3). */
export function canRollBack(snapshot: SnapshotInfo): boolean {
  return snapshot.batch_id !== null && snapshot.kind === 'agent' && !snapshot.rolled_back
}

export type PatchLineTone = 'added' | 'removed' | 'hunk' | 'plain'

/** A patch is plain text coloured only by each line's first character (06 6.3). */
export function patchLineTone(line: string): PatchLineTone {
  if (line.startsWith('+')) return 'added'
  if (line.startsWith('-')) return 'removed'
  if (line.startsWith('@')) return 'hunk'
  return 'plain'
}

const TONE_CLASS: Readonly<Record<PatchLineTone, string>> = {
  added: 'text-success',
  removed: 'text-critical',
  hunk: 'text-accent',
  plain: 'text-fg',
}

function formatTime(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'short' }).format(date)
}

/** GET /api/git/snapshots with files and diffs on demand; agent batches can be rolled back after a preview. */
export function SnapshotList({ limit = SNAPSHOT_LIMIT }: { limit?: number }) {
  const t = useT()
  const params = { limit }
  const snapshots = useQuery({
    queryKey: keys.snapshots(params),
    queryFn: ({ signal }) => listSnapshots(params, signal),
  })
  if (snapshots.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (snapshots.isError) return <ErrorPanel error={snapshots.error} onRetry={() => void snapshots.refetch()} />
  if (snapshots.data.items.length === 0) return <EmptyState title={t('overview.snapshotsEmpty')} />
  return (
    <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
      {snapshots.data.items.map((snapshot) => (
        <SnapshotRow key={snapshot.sha} snapshot={snapshot} />
      ))}
    </ul>
  )
}

function SnapshotRow({ snapshot }: { snapshot: SnapshotInfo }) {
  const t = useT()
  const language = useLanguage()
  const [open, setOpen] = useState(false)
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <li className="flex flex-col text-sm" data-sha={snapshot.sha}>
      <div className="flex items-center gap-2 px-3 py-2">
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
          aria-expanded={open}
          aria-label={t('overview.showFiles', { subject: snapshot.subject })}
          onClick={() => setOpen((value) => !value)}
        >
          <Chevron size={14} className="shrink-0 text-muted" aria-hidden="true" />
          <span className="shrink-0 text-xs text-muted">{formatTime(language, snapshot.committed_at)}</span>
          <span className="shrink-0 rounded border border-border px-1.5 text-xs">{t(KIND_KEYS[snapshot.kind])}</span>
          <span className="min-w-0 flex-1 truncate">{snapshot.subject}</span>
          <span className="shrink-0 text-xs text-muted">{t('overview.files', { count: snapshot.files_changed })}</span>
          {snapshot.rolled_back && (
            <span className="shrink-0 rounded bg-warning/10 px-1.5 text-xs text-warning">
              {t('overview.rolledBack')}
            </span>
          )}
        </button>
        {canRollBack(snapshot) && snapshot.batch_id !== null && (
          <button
            type="button"
            className={`${buttonClass.ghost} shrink-0 px-2 py-0.5 text-xs`}
            onClick={() => setUi({ modal: { kind: 'rollbackPreview', batchId: snapshot.batch_id ?? '' } })}
          >
            <Undo2 size={12} aria-hidden="true" />
            {t('overview.rollback')}
          </button>
        )}
      </div>
      {open && <SnapshotFiles sha={snapshot.sha} />}
    </li>
  )
}

function SnapshotFiles({ sha }: { sha: string }) {
  const t = useT()
  const [selected, setSelected] = useState<string | null>(null)
  const files = useQuery({ queryKey: keys.snapshotFiles(sha), queryFn: ({ signal }) => getSnapshotFiles(sha, signal) })
  return (
    <div className="flex flex-col gap-2 border-t border-border bg-surface-alt/40 px-3 py-2">
      {files.isPending && <p className="text-xs text-muted">{t('common.loading')}</p>}
      {files.isError && <ErrorPanel error={files.error} onRetry={() => void files.refetch()} />}
      {files.isSuccess && files.data.items.length === 0 && (
        <p className="text-xs text-muted">{t('overview.noFiles')}</p>
      )}
      {files.isSuccess && files.data.items.length > 0 && (
        <ul className="flex flex-col gap-0.5">
          {files.data.items.map((file) => (
            <li key={file.path}>
              <button
                type="button"
                aria-pressed={selected === file.path}
                className={`flex w-full items-center gap-2 rounded px-1.5 py-0.5 text-left text-xs hover:bg-surface-alt ${
                  selected === file.path ? 'bg-surface-alt' : ''
                }`}
                onClick={() => setSelected(file.path)}
              >
                <span className="w-3 shrink-0 font-mono text-muted">{file.status}</span>
                <span className="min-w-0 truncate font-mono">{file.path}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {files.isSuccess && files.data.items.length > 0 && selected === null && (
        <p className="text-xs text-muted">{t('overview.chooseFile')}</p>
      )}
      {selected !== null && <SnapshotPatch sha={sha} path={selected} />}
    </div>
  )
}

function SnapshotPatch({ sha, path }: { sha: string; path: string }) {
  const t = useT()
  const diff = useQuery({
    queryKey: keys.snapshotDiff(sha, path),
    queryFn: ({ signal }) => getSnapshotDiff(sha, path, signal),
  })
  if (diff.isPending) return <p className="text-xs text-muted">{t('common.loading')}</p>
  if (diff.isError) return <ErrorPanel error={diff.error} onRetry={() => void diff.refetch()} />
  return (
    <div className="flex flex-col gap-1">
      <pre className="max-h-96 overflow-auto rounded border border-border bg-surface p-2 font-mono text-xs leading-5">
        {diff.data.patch.split('\n').map((line, index) => (
          <span key={index} className={`block ${TONE_CLASS[patchLineTone(line)]}`} data-tone={patchLineTone(line)}>
            {line === '' ? ' ' : line}
          </span>
        ))}
      </pre>
      {diff.data.truncated && <p className="text-xs text-warning">{t('overview.patchTruncated')}</p>}
    </div>
  )
}
