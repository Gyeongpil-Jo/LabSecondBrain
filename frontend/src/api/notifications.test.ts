import { confirmNotification, dismissNotification, listNotifications } from '@/api/notifications'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'list_notifications_defaults_to_open',
    route: 'GET /api/notifications',
    call: () => listNotifications(),
    query: { state: 'open' },
  },
  {
    name: 'list_notifications_sends_state_limit_before',
    route: 'GET /api/notifications',
    call: () => listNotifications({ state: 'all', limit: 5, before: '2026-12-06T10:00:00+09:00' }),
    query: { state: 'all', limit: '5', before: '2026-12-06T10:00:00+09:00' },
  },
  {
    name: 'confirm_notification_posts_without_body',
    route: 'POST /api/notifications/:id/confirm',
    call: () => confirmNotification('n1'),
    params: { id: 'n1' },
  },
  {
    name: 'confirm_generated_blocked_sends_current_sha_as_if_match',
    route: 'POST /api/notifications/:id/confirm',
    call: () => confirmNotification('n1', SHA),
    ifMatch: SHA,
  },
  {
    name: 'dismiss_notification_posts_without_body',
    route: 'POST /api/notifications/:id/dismiss',
    call: () => dismissNotification('n1'),
    params: { id: 'n1' },
  },
]

describe('notifications api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
