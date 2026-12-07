import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { AuditReport, AuditSummary, Job, ProfileDetail } from '@/api/types'
import { KpiCards } from '@/components/overview/KpiCards'
import { AuditActions } from '@/components/overview/AuditActions'
import { AuditReports } from '@/components/overview/AuditReports'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

const SUMMARY: AuditSummary = {
  pending_analysis: 3,
  quality_check: 1,
  pending_candidates: 7,
  lineage_warnings: 2,
  broken_links: 4,
  data_path_issues: 0,
  orphans: 5,
  profile_issues: 6,
}

const PROFILE = {
  id: 'computational-sim',
  profile: {
    analysis: {
      entity: 'sim_run',
      state_field: 'status',
      pending_value: 'raw',
      done_value: 'processed',
      quality_field: 'quality',
      data_path_field: 'data_path',
    },
  },
} as unknown as ProfileDetail

const REPORT: AuditReport = {
  path: '90_Dashboards/Audit 2026-12-06.md',
  name: 'Audit 2026-12-06',
  date: '2026-12-06',
  profile: 'computational-sim',
  mtime: '2026-12-06T09:00:00+09:00',
  sha256: 'a'.repeat(64),
}

function setup(reports: AuditReport[] = [REPORT]) {
  return mockApi({
    'GET /api/audit/summary': json(SUMMARY),
    'GET /api/audit/reports': json({ items: reports }),
    'GET /api/profiles/:id': json(PROFILE),
  })
}

function renderCards() {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<KpiCards />, { client })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('KpiCards', () => {
  it('test_kpi_pending_analysis_opens_tables_with_state_filter', async () => {
    setup()
    const { router } = renderCards()
    const card = await screen.findByRole('button', { name: /Waiting for analysis/ })
    await waitFor(() => expect(card).toHaveTextContent('3'))
    await waitFor(() => expect(card).toBeEnabled())
    await userEvent.click(card)
    expect(router.state.location.pathname).toBe('/tables')
    expect(router.state.location.search).toBe('?type=sim_run')
    expect(router.state.location.state).toEqual({
      filters: [{ field: 'status', value: { kind: 'enum', anyOf: ['raw'] } }],
    })
  })

  it('test_kpi_quality_and_candidates_cards_navigate', async () => {
    setup()
    const { router } = renderCards()
    const quality = await screen.findByRole('button', { name: /Quality to check/ })
    await waitFor(() => expect(quality).toBeEnabled())
    await userEvent.click(quality)
    expect(router.state.location.state).toEqual({
      filters: [{ field: 'quality', value: { kind: 'enum', anyOf: ['check'] } }],
    })
    await userEvent.click(screen.getByRole('button', { name: /Waiting for approval/ }))
    expect(router.state.location.pathname).toBe('/approvals')
    expect(router.state.location.search).toBe('?decision=pending')
  })

  it('test_kpi_other_cards_open_latest_report_or_suggest_audit', async () => {
    setup()
    const { router } = renderCards()
    await userEvent.click(await screen.findByRole('button', { name: /Broken links/ }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/workspace'))
    expect(router.state.location.search).toContain(encodeURIComponent(REPORT.path))
  })

  it('test_kpi_without_report_suggests_running_audit', async () => {
    const api = setup([])
    api.set({
      'POST /api/audit/run': json(
        {
          job: {
            id: 'j1',
            kind: 'vault_audit',
            key: '',
            state: 'queued',
            deduplicated: false,
            created_at: '2026-12-06T10:00:00+09:00',
            started_at: null,
            finished_at: null,
            batch_ids: [],
            result: null,
            error: null,
          } satisfies Job,
        },
        { status: 202 },
      ),
    })
    renderCards()
    await waitFor(() => expect(api.calls('GET /api/audit/reports')).toHaveLength(1))
    await userEvent.click(await screen.findByRole('button', { name: /Orphan notes/ }))
    expect(await screen.findByText(/There is no audit report yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Run the vault audit' }))
    await waitFor(() => expect(api.calls('POST /api/audit/run')).toHaveLength(1))
  })

  it('test_kpi_without_analysis_block_disables_analysis_cards', async () => {
    mockApi({
      'GET /api/audit/summary': json(SUMMARY),
      'GET /api/audit/reports': json({ items: [] }),
      'GET /api/profiles/:id': json({ ...PROFILE, profile: {} }),
    })
    renderCards()
    const card = await screen.findByRole('button', { name: /Waiting for analysis/ })
    expect(card).toBeDisabled()
    expect(card).toHaveAttribute('title', 'The active profile declares no analysis.')
  })
})

describe('AuditActions', () => {
  it('test_audit_actions_report_deduplicated_job_and_respect_gates', async () => {
    const job: Job = {
      id: 'j2',
      kind: 'ppt_rescan',
      key: '',
      state: 'queued',
      deduplicated: true,
      created_at: '2026-12-06T10:00:00+09:00',
      started_at: null,
      finished_at: null,
      batch_ids: [],
      result: null,
      error: null,
    }
    mockApi({ 'POST /api/ppt/rescan': json({ job }, { status: 202 }) })
    const client = createTestQueryClient()
    seedShell(client, statusFixture({ active_profile: null }))
    renderWithProviders(<AuditActions />, { client })
    expect(screen.getByRole('button', { name: 'Run the vault audit' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Rescan the PPT folder' }))
    await waitFor(() => expect(getUi().notices.at(-1)?.text).toBe('The same job is already queued.'))
  })
})

describe('AuditReports', () => {
  it('test_audit_reports_without_date_or_profile_show_dash', async () => {
    // vault_auditor.py lists a report whose frontmatter lacks date or profile with null values.
    mockApi({
      'GET /api/audit/reports': json({ items: [{ ...REPORT, date: null, profile: null, sha256: null }] }),
    })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<AuditReports />, { client })
    const item = await screen.findByRole('button', { name: /Audit 2026-12-06/ })
    expect(item).toHaveTextContent('Audit 2026-12-06——')
  })
})
