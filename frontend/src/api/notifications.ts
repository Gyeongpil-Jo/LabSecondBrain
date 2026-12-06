// 05 3.14 (notifications.py), notification shapes of 03 8.3.

import { apiGet, apiSend, segment } from '@/api/client'
import { OPEN_NOTIFICATIONS } from '@/api/keys'
import type { ItemList, Notification, NotificationConfirmResult, NotificationListParams } from '@/api/types'

/** Default: open notifications, limit 100. */
export function listNotifications(
  params: NotificationListParams = OPEN_NOTIFICATIONS,
  signal?: AbortSignal,
): Promise<ItemList<Notification>> {
  return apiGet('/api/notifications', params, { signal })
}

/**
 * Runs the action the server stored with the notification. No body.
 * `generated_blocked` needs `ifMatch`, the sha256 of the current file (PendingDetail.current.sha256).
 * 404 notification_not_found, 409 notification_closed, 422 no_action.
 */
export function confirmNotification(id: string, ifMatch?: string): Promise<NotificationConfirmResult> {
  return apiSend('POST', `/api/notifications/${segment(id)}/confirm`, { ifMatch })
}

/** For generated_blocked this is "내 것 유지". 404 notification_not_found. */
export function dismissNotification(id: string): Promise<{ notification: Notification }> {
  return apiSend('POST', `/api/notifications/${segment(id)}/dismiss`)
}
