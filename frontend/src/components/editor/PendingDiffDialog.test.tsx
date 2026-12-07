import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { Notification, PendingDetail } from '@/api/types'
import { getEditorCompare, setEditorCompare } from '@/components/editor/compare'
import { SHA_A, SHA_B } from '@/components/editor/fixtures'
import { PendingDiffDialog, blockedNotificationFor } from '@/components/editor/PendingDiffDialog'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { json, mockApi } from '@/test/api'

const PATH = 'PPT/deck.import.md'

const DETAIL: PendingDetail = {
  id: 'p1',
  path: PATH,
  reason: 'body_edited',
  created_at: '2026-12-06T09:00:00+09:00',
  origin_detail: 'worker:ppt_import',
  action: 'overwrite',
  dismissed: false,
  current: { sha256: SHA_A, text: 'kept line\nold line\n' },
  proposed: { sha256: SHA_B, text: 'kept line\nnew line\n' },
}

function notification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: 'n1',
    type: 'generated_blocked',
    severity: 'warning',
    state: 'open',
    path: PATH,
    params: { pending_id: 'p1' },
    actions: ['confirm', 'dismiss'],
    count: 1,
    created_at: '2026-12-06T09:00:00+09:00',
    updated_at: '2026-12-06T09:00:00+09:00',
    ...overrides,
  }
}

function setup(items: Notification[]) {
  const client = createTestQueryClient()
  seedShell(client)
  const api = mockApi({
    'GET /api/pending/:id': json(DETAIL),
    'GET /api/notifications': json({ items }),
    'POST /api/notifications/:id/confirm': json({
      notification: notification({ state: 'resolved' }),
      result: { executed: true, job_id: null, reason: null },
    }),
    'POST /api/notifications/:id/dismiss': json({ notification: notification({ state: 'dismissed' }) }),
  })
  const onClose = vi.fn()
  const rendered = renderWithProviders(<PendingDiffDialog pendingId="p1" notificationId="n1" onClose={onClose} />, {
    client,
  })
  return { ...rendered, api, onClose }
}

describe('PendingDiffDialog', () => {
  afterEach(() => setEditorCompare(null))

  it('test_pending_adopt_confirms_notification_with_current_sha256', async () => {
    const { api, onClose } = setup([notification()])
    const dialog = await screen.findByRole('dialog', { name: 'Pending generated version' })
    expect(await within(dialog).findByText('new line')).toBeInTheDocument()
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Use the new version' }))
    await waitFor(() => expect(api.calls('POST /api/notifications/:id/confirm')).toHaveLength(1))
    const request = api.last('POST /api/notifications/:id/confirm')
    expect(request?.params.id).toBe('n1')
    expect(request?.headers.get('If-Match')).toBe(`"${SHA_A}"`)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
  })

  it('test_pending_keep_mine_dismisses_notification', async () => {
    const { api } = setup([notification()])
    fireEvent.click(await screen.findByRole('button', { name: 'Keep mine' }))
    await waitFor(() => expect(api.calls('POST /api/notifications/:id/dismiss')).toHaveLength(1))
  })

  it('test_pending_without_notification_offers_only_diff_and_merge', async () => {
    const { router, onClose } = setup([])
    expect(
      await screen.findByText('The notification for this change is closed. You can still compare and merge.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Use the new version' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Merge in the editor' }))
    expect(getEditorCompare()).toEqual({ path: PATH, kind: 'proposed', text: DETAIL.proposed.text })
    expect(onClose).toHaveBeenCalled()
    await waitFor(() => expect(router.state.location.search).toBe(`?path=${encodeURIComponent(PATH)}`))
  })

  it('test_blocked_notification_matched_by_pending_id_and_open_state', () => {
    const items = [
      notification({ id: 'x', params: { pending_id: 'other' } }),
      notification({ id: 'closed', state: 'resolved' }),
      notification({ id: 'n2' }),
    ]
    expect(blockedNotificationFor(items, 'p1')?.id).toBe('n2')
    expect(blockedNotificationFor(items, 'p1', 'missing')?.id).toBe('n2')
    expect(blockedNotificationFor(items, 'none')).toBeNull()
  })
})
