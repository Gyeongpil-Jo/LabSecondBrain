import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { Job, ListPage } from '@/api/types'
import { JobTray, settledJobNotice, trackJob } from '@/components/shell/JobTray'
import { createTestQueryClient, renderWithProviders } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

const TS = '2026-12-06T10:00:00+09:00'

function job(overrides: Partial<Job> = {}): Job {
  return {
    id: 'j1',
    kind: 'analyze',
    key: '20_Measurements/Raman/R-01.md',
    state: 'running',
    deduplicated: false,
    created_at: TS,
    started_at: TS,
    finished_at: null,
    batch_ids: [],
    result: null,
    error: null,
    ...overrides,
  }
}

function page(items: Job[]): ListPage<Job> {
  return { items, total: items.length, limit: 50, offset: 0 }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('JobTray', () => {
  it('test_job_tray_groups_active_and_finished_with_rollback_link', async () => {
    mockApi({
      'GET /api/jobs': json(
        page([
          job({ id: 'a', state: 'running' }),
          job({ id: 'b', kind: 'vault_audit', state: 'queued', key: '2026-12-06' }),
          job({ id: 'c', kind: 'ppt_import', state: 'succeeded', finished_at: TS, batch_ids: ['batch-9'] }),
          job({ id: 'd', state: 'failed', finished_at: TS, error: { code: 'raw_not_found', message: 'x' } }),
        ]),
      ),
    })
    renderWithProviders(<JobTray />)
    await userEvent.click(await screen.findByRole('button', { name: 'Jobs, 2 running' }))
    const active = screen.getByRole('region', { name: 'Running and queued' })
    expect(within(active).getAllByRole('listitem')).toHaveLength(2)
    expect(within(active).getByText('Vault audit')).toBeInTheDocument()
    const recent = screen.getByRole('region', { name: 'Recently finished' })
    expect(within(recent).getByText('Nothing exists at the raw data path.')).toBeInTheDocument()
    await userEvent.click(within(recent).getByRole('button', { name: 'Rollback preview' }))
    expect(getUi().modal).toEqual({ kind: 'rollbackPreview', batchId: 'batch-9' })
  })

  it('test_track_job_inserts_into_cached_lists_and_reports_deduplicated', () => {
    const client = createTestQueryClient()
    client.setQueryData(keys.jobs(), page([job({ id: 'old', state: 'succeeded' })]))
    trackJob(client, job({ id: 'new', kind: 'vault_audit', state: 'queued' }), 'en')
    expect(client.getQueryData<ListPage<Job>>(keys.jobs())?.items.map((item) => item.id)).toEqual(['new', 'old'])
    expect(getUi().notices.at(-1)?.text).toBe('Started: Vault audit')

    trackJob(client, job({ id: 'new', kind: 'vault_audit', state: 'queued', deduplicated: true }), 'en')
    expect(client.getQueryData<ListPage<Job>>(keys.jobs())?.items).toHaveLength(2)
    expect(getUi().notices.at(-1)?.text).toBe('The same job is already queued.')
  })

  it('test_settled_job_notice_uses_error_code_message', () => {
    expect(settledJobNotice('en', job({ state: 'succeeded' }))).toBeNull()
    expect(settledJobNotice('en', job({ state: 'failed', error: { code: 'knap_timeout', message: 'x' } }))).toEqual({
      tone: 'critical',
      text: 'Analysis failed: The template engine timed out.',
    })
    expect(
      settledJobNotice(
        'ko',
        job({ kind: 'ppt_rescan', state: 'suspended', error: { code: 'writes_suspended', message: '' } }),
      ),
    ).toEqual({ tone: 'warning', text: 'PPT 폴더 재스캔 중단: 쓰기가 중단되었습니다.' })
  })
})
