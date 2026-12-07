import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { Bell, CircleExclamationPoint, Info, TriangleExclamationPoint } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { ERROR_CODES } from '@/api/codes'
import { keys } from '@/api/keys'
import { confirmNotification, dismissNotification, listNotifications } from '@/api/notifications'
import type { ItemList, Notification, NotificationSeverity } from '@/api/types'
import { Drawer } from '@/components/common/Drawer'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { buttonClass, iconButtonClass, linkClass } from '@/components/common/styles'
import { PROFILE_SETTINGS_URL, suspensionReasonText } from '@/components/shell/StatusBanner'
import {
  codeMessage,
  errorMessage,
  hasCodeMessage,
  translate,
  useLanguage,
  useT,
  type Language,
  type MessageParams,
} from '@/i18n'
import { pushNotice, setUi } from '@/lib/store'

const KNOWN_ERROR_CODES: ReadonlySet<string> = new Set(ERROR_CODES)

const SEVERITY_ICON = {
  info: Info,
  warning: TriangleExclamationPoint,
  error: CircleExclamationPoint,
} as const satisfies Record<NotificationSeverity, unknown>

const SEVERITY_CLASS: Readonly<Record<NotificationSeverity, string>> = {
  info: 'text-muted',
  warning: 'text-warning',
  error: 'text-critical',
}

function paramText(value: unknown): string | null {
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

/**
 * The text of a notification from its `type` and `params` (06 2.6, 03 8.2).
 * `params.code` is shown with its error message (`ppt_failed` also carries the guardrail code that
 * refused the import write); a code without a message reads as `error.unknown` with the raw code.
 * `params.reason` is shown with its text when it is a write suspension reason.
 */
export function notificationText(language: Language, notification: Notification): string {
  const params: Record<string, string> = {}
  for (const [name, value] of Object.entries(notification.params)) {
    const text = paramText(value)
    if (text !== null) params[name] = text
  }
  const code = params.code
  if (code !== undefined) params.code = codeMessage(language, 'error', code)
  const reason = params.reason === undefined ? null : suspensionReasonText(language, params.reason)
  if (reason !== null) params.reason = reason
  if (!hasCodeMessage('notification', notification.type)) {
    return translate(language, 'error.unknown', { code: notification.type })
  }
  return codeMessage(language, 'notification', notification.type, params as MessageParams)
}

/**
 * `ConfirmResult.reason` (03 8.1) as text: workers_unavailable, or the unwaivable condition of
 * the analysis pre-check (needs_path, not_analyzable, raw_*, ...). Unknown codes stay as sent.
 */
export function confirmReasonText(language: Language, reason: string | null): string {
  if (reason === null) return '—'
  return KNOWN_ERROR_CODES.has(reason) ? codeMessage(language, 'error', reason) : reason
}

/** The deck of a pathless PPT notification (03 8.2 params.source_path, relative to the PPT folder). */
export function sourcePathOf(notification: Notification): string | null {
  if (notification.path !== null) return null
  const source = notification.params.source_path
  return typeof source === 'string' && source !== '' ? source : null
}

/** The pending id of a generated_blocked notification (03 8.2 params.pending_id). */
export function pendingIdOf(notification: Notification): string | null {
  const id = notification.params.pending_id
  return typeof id === 'string' && id !== '' ? id : null
}

/** Replaces or removes a notification in the cached lists after confirm or dismiss. */
function storeNotification(client: QueryClient, notification: Notification): void {
  for (const query of client.getQueryCache().findAll({ queryKey: ['notifications', 'list'] })) {
    const page = query.state.data as ItemList<Notification> | undefined
    if (page === undefined) continue
    const args = query.queryKey[2] as { state?: string } | undefined
    const listState = args?.state ?? 'open'
    const fits = listState === 'all' || listState === notification.state
    const items = fits
      ? page.items.map((item) => (item.id === notification.id ? notification : item))
      : page.items.filter((item) => item.id !== notification.id)
    client.setQueryData(query.queryKey, { ...page, items })
  }
}

function formatTime(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'short' }).format(date)
}

function baseName(path: string): string {
  const name = path.slice(path.lastIndexOf('/') + 1)
  return name.replace(/\.md$/i, '')
}

export function NotificationItem({ notification }: { notification: Notification }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const Icon = SEVERITY_ICON[notification.severity] ?? Info
  const blocked = notification.type === 'generated_blocked'
  const pendingId = pendingIdOf(notification)
  const sourcePath = sourcePathOf(notification)

  const onError = (error: unknown): void => {
    pushNotice('critical', errorMessage(language, error))
  }
  const confirm = useMutation({
    mutationFn: () => confirmNotification(notification.id),
    onSuccess: ({ notification: updated, result }) => {
      storeNotification(client, updated)
      if (!result.executed) {
        pushNotice(
          'warning',
          translate(language, 'notifications.notRun', { reason: confirmReasonText(language, result.reason) }),
        )
      } else {
        pushNotice('success', translate(language, 'notifications.queued'))
        void client.invalidateQueries({ queryKey: ['jobs'] })
      }
    },
    onError,
  })
  const dismiss = useMutation({
    mutationFn: () => dismissNotification(notification.id),
    onSuccess: ({ notification: updated }) => storeNotification(client, updated),
    onError,
  })
  const busy = confirm.isPending || dismiss.isPending

  return (
    <li className="flex gap-3 border-b border-border px-4 py-3 text-sm" data-notification-type={notification.type}>
      <Icon size={16} className={`mt-0.5 shrink-0 ${SEVERITY_CLASS[notification.severity]}`} aria-hidden="true" />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="text-fg">
          {notificationText(language, notification)}
          {notification.count > 1 && (
            <span className="ml-1.5 text-xs text-muted">
              {t('notifications.repeated', { count: notification.count })}
            </span>
          )}
        </p>
        {notification.path !== null && (
          <NoteLink className="self-start truncate text-xs" name={baseName(notification.path)} path={notification.path}>
            {notification.path}
          </NoteLink>
        )}
        {sourcePath !== null && <p className="truncate font-mono text-xs text-muted">{sourcePath}</p>}
        <p className="text-xs text-muted">{formatTime(language, notification.updated_at)}</p>
        <div className="mt-1 flex flex-wrap gap-2">
          {notification.actions.includes('confirm') &&
            (blocked ? (
              <button
                type="button"
                className={buttonClass.secondary}
                disabled={pendingId === null}
                onClick={() => {
                  if (pendingId === null) return
                  setUi({ modal: { kind: 'pendingDiff', pendingId, notificationId: notification.id } })
                }}
              >
                {t('notifications.reviewChanges')}
              </button>
            ) : (
              <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => confirm.mutate()}>
                {t('notifications.confirm')}
              </button>
            ))}
          {notification.actions.includes('dismiss') && (
            <button type="button" className={buttonClass.ghost} disabled={busy} onClick={() => dismiss.mutate()}>
              {blocked ? t('notifications.keepMine') : t('notifications.dismiss')}
            </button>
          )}
          {notification.type === 'audit_ready' && notification.path !== null && (
            <NoteLink className="self-center text-sm" name={baseName(notification.path)} path={notification.path}>
              {t('notifications.openReport')}
            </NoteLink>
          )}
          {notification.type === 'plugin_untrusted' && (
            <Link to={PROFILE_SETTINGS_URL} className={`${linkClass} self-center`}>
              {t('notifications.openProfiles')}
            </Link>
          )}
        </div>
      </div>
    </li>
  )
}

export type NotificationListProps = {
  /** Show at most this many (Overview shows 5). */
  limit?: number
  className?: string
}

/** Open notifications from GET /api/notifications; WebSocket events keep the cache current (06 2.3). */
export function NotificationList({ limit, className = '' }: NotificationListProps) {
  const t = useT()
  const notifications = useQuery({
    queryKey: keys.notifications(),
    queryFn: ({ signal }) => listNotifications(undefined, signal),
  })
  if (notifications.isPending) return <p className="px-4 py-3 text-sm text-muted">{t('common.loading')}</p>
  if (notifications.isError) {
    return <ErrorPanel className="m-4" error={notifications.error} onRetry={() => void notifications.refetch()} />
  }
  const items = limit === undefined ? notifications.data.items : notifications.data.items.slice(0, limit)
  if (items.length === 0) return <EmptyState title={t('notifications.empty')} />
  return (
    <ul className={className}>
      {items.map((notification) => (
        <NotificationItem key={notification.id} notification={notification} />
      ))}
    </ul>
  )
}

export type NotificationCenterProps = {
  /** status.open_notifications */
  count: number
}

/** The bell in the header and the notification drawer (06 2.4). */
export function NotificationCenter({ count }: NotificationCenterProps) {
  const t = useT()
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        className={`${iconButtonClass} relative`}
        aria-label={t('notifications.button', { count })}
        onClick={() => setOpen(true)}
      >
        <Bell size={16} aria-hidden="true" />
        {count > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-4 rounded-full bg-accent px-1 text-[10px] leading-4 text-accent-fg">
            {count}
          </span>
        )}
      </button>
      <Drawer open={open} onClose={() => setOpen(false)} title={t('notifications.title')}>
        {open && <NotificationList />}
      </Drawer>
    </>
  )
}
