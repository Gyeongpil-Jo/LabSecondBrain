// 06 5.4 step 7: a generated file was not overwritten because it was edited.
// Shows current vs proposed. "새 것 채택" confirms the generated_blocked
// notification with If-Match: current.sha256, "내 것 유지" dismisses it, and
// "편집기에서 합치기" opens the note with the proposed text beside it.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { areaKey, keys } from '@/api/keys'
import { getPending } from '@/api/notes'
import { confirmNotification, dismissNotification, listNotifications } from '@/api/notifications'
import type { Notification, PendingDetail } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { DiffView } from '@/components/common/DiffView'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { setEditorCompare } from '@/components/editor/compare'
import { errorMessage, translate, useLanguage, useT } from '@/i18n'
import { pushNotice } from '@/lib/store'
import { openNote } from '@/nav'

export type PendingDiffDialogProps = {
  pendingId: string
  /** The generated_blocked notification that opened the dialog, when known. */
  notificationId?: string | null
  onClose: () => void
  /** Overrides "편집기에서 합치기"; the default opens the note with the proposed text beside it. */
  onMergeInEditor?: (detail: PendingDetail) => void
}

/** The open generated_blocked notification for a pending id (06 5.4 step 7). */
export function blockedNotificationFor(
  notifications: readonly Notification[],
  pendingId: string,
  notificationId?: string | null,
): Notification | null {
  const candidates = notifications.filter(
    (item) => item.state === 'open' && item.type === 'generated_blocked' && item.params.pending_id === pendingId,
  )
  return candidates.find((item) => item.id === notificationId) ?? candidates[0] ?? null
}

export function PendingDiffDialog({ pendingId, notificationId, onClose, onMergeInEditor }: PendingDiffDialogProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const pending = useQuery({
    queryKey: keys.pending(pendingId),
    queryFn: ({ signal }) => getPending(pendingId, signal),
  })
  const open = useQuery({
    queryKey: keys.notifications(),
    queryFn: ({ signal }) => listNotifications(undefined, signal),
  })
  const detail = pending.data
  const notification = blockedNotificationFor(open.data?.items ?? [], pendingId, notificationId)

  const settle = (): void => {
    void client.invalidateQueries({ queryKey: areaKey('notifications') })
    if (detail !== undefined) {
      void client.invalidateQueries({ queryKey: keys.noteFile(detail.path) })
      void client.invalidateQueries({ queryKey: keys.links(detail.path) })
    }
    void client.invalidateQueries({ queryKey: keys.pending(pendingId) })
    onClose()
  }
  const onError = (error: unknown): void => {
    pushNotice('critical', errorMessage(language, error))
  }
  const adopt = useMutation({
    mutationFn: (target: Notification) => confirmNotification(target.id, detail?.current?.sha256 ?? undefined),
    onSuccess: ({ result }) => {
      if (!result.executed) {
        pushNotice('warning', translate(language, 'notifications.notRun', { reason: result.reason ?? '—' }))
      }
      settle()
    },
    onError,
  })
  const keep = useMutation({
    mutationFn: (target: Notification) => dismissNotification(target.id),
    onSuccess: settle,
    onError,
  })
  const busy = adopt.isPending || keep.isPending

  const merge = (): void => {
    if (detail === undefined) return
    if (onMergeInEditor !== undefined) onMergeInEditor(detail)
    else {
      setEditorCompare({ path: detail.path, kind: 'proposed', text: detail.proposed.text })
      openNote(detail.path)
    }
    onClose()
  }

  const footer = (
    <>
      <button type="button" className={buttonClass.ghost} onClick={onClose}>
        {t('common.close')}
      </button>
      <button type="button" className={buttonClass.secondary} disabled={detail === undefined} onClick={merge}>
        {t('editor.mergeInEditor')}
      </button>
      {notification !== null && (
        <>
          <button
            type="button"
            className={buttonClass.secondary}
            disabled={busy || detail === undefined}
            onClick={() => keep.mutate(notification)}
          >
            {t('editor.keepMine')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={busy || detail === undefined}
            onClick={() => adopt.mutate(notification)}
          >
            {t('editor.adoptNew')}
          </button>
        </>
      )}
    </>
  )

  return (
    <Dialog
      open
      onClose={onClose}
      size="xl"
      title={t('editor.pendingTitle')}
      description={detail === undefined ? undefined : t('editor.pendingDescription', { path: detail.path })}
      footer={footer}
    >
      {pending.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {pending.isError && <ErrorPanel error={pending.error} onRetry={() => void pending.refetch()} />}
      {detail !== undefined && (
        <div className="flex flex-col gap-2">
          <p className="text-xs text-muted">
            {detail.reason === 'body_edited' ? t('editor.reasonBodyEdited') : t('editor.reasonStampMissing')}
          </p>
          {detail.current === null && <p className="text-sm text-warning">{t('editor.pendingCurrentMissing')}</p>}
          {notification === null && open.isSuccess && (
            <p className="text-sm text-muted">{t('editor.pendingNoNotification')}</p>
          )}
          <DiffView
            before={detail.current?.text ?? ''}
            after={detail.proposed.text}
            beforeLabel={t('editor.pendingCurrent')}
            afterLabel={t('editor.pendingProposed')}
          />
        </div>
      )}
    </Dialog>
  )
}

export default PendingDiffDialog
