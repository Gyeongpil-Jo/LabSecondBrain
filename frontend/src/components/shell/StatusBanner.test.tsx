import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StatusBanner, statusBanners, writesSuspendedCause } from '@/components/shell/StatusBanner'
import { renderWithProviders, statusFixture } from '@/components/shell/testing'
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
