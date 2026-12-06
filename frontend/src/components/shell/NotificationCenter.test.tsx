import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { Notification } from '@/api/types'
import { ModalHost } from '@/components/shell/ModalHost'
import {
  confirmReasonText,
  NotificationCenter,
  NotificationList,
  notificationText,
} from '@/components/shell/NotificationCenter'
import { createTestQueryClient, renderWithProviders } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

const TS = '2026-12-06T10:00:00+09:00'

function notification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: 'n1',
    type: 'audit_ready',
    severity: 'info',
    state: 'open',
    path: null,
    params: {},
    actions: ['dismiss'],
    count: 1,
    created_at: TS,
    updated_at: TS,
    ...overrides,
  }
}

const blocked = notification({
  id: 'n-blocked',
  type: 'generated_blocked',
  severity: 'warning',
  path: '60_PPT/Imports/deck.import.md',
  params: { pending_id: 'p-123' },
  actions: ['confirm', 'dismiss'],
})
const report = notification({ id: 'n-report', type: 'audit_ready', path: '90_Dashboards/Audit 2026-12-06.md' })
const pptFailed = notification({
  id: 'n-ppt',
  type: 'ppt_failed',
  severity: 'error',
  path: null,
  params: { code: 'encrypted' },
  actions: ['confirm', 'dismiss'],
  count: 3,
})
const untrusted = notification({ id: 'n-plugin', type: 'plugin_untrusted', severity: 'warning' })
const future = notification({ id: 'n-future', type: 'brand_new_type' })

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('NotificationCenter', () => {
  it('test_notification_text_by_type_and_params', () => {
    expect(notificationText('en', pptFailed)).toBe('A slide deck could not be imported: encrypted')
    expect(
      notificationText('en', notification({ type: 'analysis_path_invalid', params: { code: 'raw_outside_root' } })),
    ).toBe('Analysis cannot run: The raw data path points outside the raw data folder.')
    expect(notificationText('ko', blocked)).toBe('사람이 고친 생성 노트라 덮어쓰지 않았습니다.')
    expect(notificationText('en', future)).toBe('Unexpected error (brand_new_type).')
  })

  it('test_notification_text_worker_codes_get_their_message', () => {
    // params.code of the PPT and analysis notifications are worker codes (03 4, 3.3).
    expect(
      notificationText(
        'en',
        notification({ type: 'ppt_failed', params: { code: 'incomplete_or_corrupt', source_path: 'a.pptx' } }),
      ),
    ).toBe('A slide deck could not be imported: The deck file stayed incomplete or is damaged.')
    expect(
      notificationText(
        'en',
        notification({ type: 'ppt_render_failed', params: { code: 'soffice_timeout', source_path: 'a.pptx' } }),
      ),
    ).toBe('Slide images could not be rendered: LibreOffice took too long to render the slides.')
    expect(
      notificationText(
        'ko',
        notification({ type: 'analysis_failed', params: { code: 'plugin_timeout', plugin_id: 'raman' } }),
      ),
    ).toBe('분석에 실패했습니다: 분석 플러그인의 시간이 초과되었습니다.')
  })

  it('test_notification_text_suspension_reason_is_translated', () => {
    // core/vault_writer.py `_suspension_reason`: git_<state>, policy_error, audit_degraded, vault_<condition>.
    expect(
      notificationText('en', notification({ type: 'writes_suspended', params: { reason: 'git_unsafe_config' } })),
    ).toBe('Automatic writes are suspended: the Git repository has settings that can run commands')
    expect(
      notificationText('en', notification({ type: 'snapshot_failed', params: { reason: 'vault_read_only' } })),
    ).toBe('A Git snapshot failed: the vault is read-only')
    expect(notificationText('en', notification({ type: 'writes_suspended', params: { reason: 'git_timeout' } }))).toBe(
      'Automatic writes are suspended: git_timeout',
    )
  })

  it('test_confirm_reason_text_known_code_is_translated_unknown_kept', () => {
    expect(confirmReasonText('en', 'workers_unavailable')).toBe(
      'Background workers are not running. Try again after the server restarts.',
    )
    expect(confirmReasonText('en', 'needs_path')).toBe('The raw data path is empty.')
    expect(confirmReasonText('en', 'brand_new_reason')).toBe('brand_new_reason')
    expect(confirmReasonText('en', null)).toBe('—')
  })

  it('test_notification_list_renders_only_offered_actions_and_type_links', async () => {
    mockApi({ 'GET /api/notifications': json({ items: [blocked, report, pptFailed, untrusted, future] }) })
    renderWithProviders(<NotificationList />)
    const items = await screen.findAllByRole('listitem')
    expect(items).toHaveLength(5)

    const [blockedItem, reportItem, pptItem, pluginItem] = items as [HTMLElement, HTMLElement, HTMLElement, HTMLElement]
    expect(within(blockedItem).getByRole('button', { name: 'Review changes' })).toBeInTheDocument()
    expect(within(blockedItem).getByRole('button', { name: 'Keep mine' })).toBeInTheDocument()
    expect(within(blockedItem).queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument()

    expect(within(reportItem).queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument()
    expect(within(reportItem).getByRole('link', { name: 'Open report' })).toHaveAttribute(
      'href',
      '/workspace?path=90_Dashboards%2FAudit%202026-12-06.md',
    )

    expect(within(pptItem).getByText('×3')).toBeInTheDocument()
    expect(within(pptItem).getByRole('button', { name: 'Confirm' })).toBeInTheDocument()
    expect(within(pluginItem).getByRole('link', { name: 'Open profile settings' })).toHaveAttribute(
      'href',
      '/settings?tab=profiles',
    )
  })

  it('test_generated_blocked_confirm_opens_pending_diff_first', async () => {
    const api = mockApi({
      'GET /api/notifications': json({ items: [blocked] }),
      'GET /api/pending/:id': json({
        id: 'p-123',
        path: '60_PPT/Imports/deck.import.md',
        reason: 'body_edited',
        created_at: TS,
        origin_detail: 'worker:ppt_import',
        action: 'overwrite',
        dismissed: false,
        current: { sha256: 'a'.repeat(64), text: 'old line\n' },
        proposed: { sha256: 'b'.repeat(64), text: 'new line\n' },
      }),
    })
    renderWithProviders(
      <>
        <NotificationList />
        <ModalHost />
      </>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Review changes' }))
    expect(getUi().modal).toEqual({ kind: 'pendingDiff', pendingId: 'p-123', notificationId: 'n-blocked' })
    expect(await screen.findByRole('dialog', { name: 'Pending generated version' })).toBeInTheDocument()
    expect(api.last('GET /api/pending/:id')?.params).toEqual({ id: 'p-123' })
    expect(api.calls('POST /api/notifications/:id/confirm')).toHaveLength(0)
  })

  it('test_confirm_and_dismiss_update_open_list', async () => {
    const api = mockApi({
      'GET /api/notifications': json({ items: [pptFailed, report] }),
      'POST /api/notifications/:id/confirm': json({
        notification: { ...pptFailed, state: 'open' },
        result: { executed: false, job_id: null, reason: 'needs_path' },
      }),
      'POST /api/notifications/:id/dismiss': json({ notification: { ...report, state: 'dismissed' } }),
    })
    const client = createTestQueryClient()
    renderWithProviders(<NotificationList />, { client })
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(getUi().notices.at(-1)?.text).toBe('Not run: The raw data path is empty.'))
    expect(api.last('POST /api/notifications/:id/confirm')?.params).toEqual({ id: 'n-ppt' })

    const reportItem = screen.getAllByRole('listitem')[1] as HTMLElement
    await userEvent.click(within(reportItem).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() =>
      expect(client.getQueryData<{ items: Notification[] }>(keys.notifications())?.items.map((n) => n.id)).toEqual([
        'n-ppt',
      ]),
    )
  })

  it('test_bell_shows_open_count_and_opens_drawer', async () => {
    mockApi({ 'GET /api/notifications': json({ items: [] }) })
    renderWithProviders(<NotificationCenter count={4} />)
    await userEvent.click(screen.getByRole('button', { name: 'Notifications, 4 open' }))
    const drawer = await screen.findByRole('dialog', { name: 'Notifications' })
    expect(await within(drawer).findByText('No open notifications.')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
