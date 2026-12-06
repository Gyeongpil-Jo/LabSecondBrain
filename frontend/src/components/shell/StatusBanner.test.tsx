import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  gitProblemText,
  StatusBanner,
  statusBanners,
  suspensionReasonText,
  writesSuspendedCause,
} from '@/components/shell/StatusBanner'
import { renderWithProviders, statusFixture } from '@/components/shell/testing'
import { translate } from '@/i18n'
import { initUi } from '@/lib/store'

const quiet = { disconnectedLong: false, staleVersion: false }

beforeEach(() => initUi({ language: 'en' }))

describe('StatusBanner', () => {
  it('test_banners_none_when_everything_is_fine', () => {
    expect(statusBanners(statusFixture(), quiet, 'en')).toEqual([])
  })

  it('test_banners_per_status_field', () => {
    const ids = (overrides: Parameters<typeof statusFixture>[0], events = quiet) =>
      statusBanners(statusFixture(overrides), events, 'en').map((banner) => banner.id)
    expect(ids({ vault: 'read_only' })).toEqual(['read-only'])
    expect(ids({ git: 'detached_head' })).toEqual(['writes-suspended'])
    expect(ids({ audit: 'degraded' })).toEqual(['writes-suspended'])
    expect(ids({ policy: 'error' })).toEqual(['writes-suspended'])
    expect(ids({ index: 'building' })).toEqual(['index-building'])
    expect(ids({ active_profile: null })).toEqual(['no-profile'])
    expect(ids({}, { disconnectedLong: true, staleVersion: false })).toEqual(['disconnected'])
    expect(ids({}, { disconnectedLong: false, staleVersion: true })).toEqual(['new-version'])
  })

  it('test_writes_suspended_cause_lists_every_problem', () => {
    expect(writesSuspendedCause(statusFixture({ git: 'operation_in_progress', policy: 'error' }), 'ko')).toBe(
      'Git 작업(merge, rebase)이 진행 중입니다, 가드레일 정책을 불러오지 못했습니다',
    )
    expect(writesSuspendedCause(statusFixture(), 'en')).toBeNull()
  })

  it('test_git_unsafe_config_suspends_writes_with_its_cause', () => {
    // core/git_manager.py GitState: unsafe_config stops automatic writes like the other Git states.
    const status = statusFixture({ git: 'unsafe_config' })
    expect(statusBanners(status, quiet, 'en').map((banner) => banner.id)).toEqual(['writes-suspended'])
    expect(writesSuspendedCause(status, 'en')).toBe('the Git repository has settings that can run commands')
    expect(gitProblemText('ko', 'unsafe_config')).toBe('Git 저장소에 명령을 실행할 수 있는 설정이 있습니다')
    expect(gitProblemText('en', 'ok')).toBeNull()
  })

  it('test_suspension_reason_text_maps_writer_reasons_and_leaves_others', () => {
    expect(suspensionReasonText('en', 'policy_error')).toBe('the guardrail policy failed to load')
    expect(suspensionReasonText('en', 'audit_degraded')).toBe('the audit log cannot be written')
    expect(suspensionReasonText('ko', 'git_detached_head')).toBe(translate('ko', 'banner.gitDetachedHead'))
    expect(suspensionReasonText('en', 'git_ok')).toBeNull()
    expect(suspensionReasonText('en', 'toString')).toBeNull()
  })

  it('test_banner_new_version_reload_button_and_disconnected_text', async () => {
    const reload = vi.fn()
    const banners = statusBanners(statusFixture(), { disconnectedLong: true, staleVersion: true }, 'ko', reload)
    expect(banners.map((banner) => banner.text)).toEqual([
      '실시간 연결 끊김. 다시 연결하는 중…',
      '새 버전이 실행 중입니다. 새로고침하세요.',
    ])
    banners[1]?.action?.onClick?.()
    expect(reload).toHaveBeenCalled()

    renderWithProviders(<StatusBanner status={statusFixture({ vault: 'read_only' })} events={quiet} />)
    expect(screen.getByRole('status')).toHaveTextContent('Read-only')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    await userEvent.tab()
  })
})
