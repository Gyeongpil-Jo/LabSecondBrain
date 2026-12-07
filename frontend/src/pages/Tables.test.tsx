import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type {
  Job,
  ListPage,
  PendingMeasurement,
  PresetList,
  PresetResult,
  ProfileDetail,
  TableQuery,
  TableResult,
  TableTypeInfo,
} from '@/api/types'
import {
  capabilitiesFixture,
  createTestQueryClient,
  renderRoutes,
  seedShell,
  statusFixture,
} from '@/components/shell/testing'
import type { TablesRouteState } from '@/lib/columns'
import { initUi } from '@/lib/store'
import { Component as Tables } from '@/pages/Tables'
import { json, mockApi, type Routes } from '@/test/api'

const HOLD = '25_Sim_Runs/SIM-261113-01.md'
const NEEDS_PATH = '25_Sim_Runs/SIM-261113-02.md'
const FREE = '25_Sim_Runs/SIM-261113-03.md'
const DONE = '25_Sim_Runs/SIM-261112-01.md'

const types: { items: TableTypeInfo[] } = {
  items: [
    {
      type: 'sim_run',
      label: { ko: '시뮬레이션 런', en: 'Simulation run' },
      profile_id: 'computational-sim',
      count: 4,
    },
    { type: 'web_clip', label: null, profile_id: null, count: 1 },
  ],
}

const profile: ProfileDetail = {
  id: 'computational-sim',
  name: { ko: '계산 시뮬레이션', en: 'Computational simulation' },
  description: null,
  source: 'builtin',
  valid: true,
  errors: [],
  cloned_from: null,
  active: true,
  editable: false,
  trust: 'not_required',
  profile: {
    entities: {
      sim_run: {
        status_enum: null,
        status_colors: { raw: '3', processed: '4' },
        fields: [
          { key: 'kind', type: 'enum', values: ['md', 'mc', 'scf'] },
          { key: 'status', type: 'enum', values: ['raw', 'processed'] },
        ],
      },
    },
    analysis: {
      entity: 'sim_run',
      selector_field: 'kind',
      state_field: 'status',
      pending_value: 'raw',
      done_value: 'processed',
      quality_field: 'quality',
      data_path_field: 'data_path',
    },
  },
}

function runRow(path: string, status: string, rmsd: number | null) {
  const name = path.split('/').at(-1)?.replace(/\.md$/, '') ?? path
  return { path, name, type: 'sim_run', values: { kind: 'md', status, rmsd_mean: rmsd } }
}

const table: TableResult = {
  columns: [
    { key: 'kind', type: 'enum', label: { ko: '종류', en: 'Kind' }, unit: null, declared: true },
    { key: 'status', type: 'enum', label: { ko: '상태', en: 'Status' }, unit: null, declared: true },
    {
      key: 'rmsd_mean',
      type: 'number',
      label: { ko: '평균 골격 RMSD', en: 'Mean RMSD' },
      unit: 'nm',
      declared: true,
    },
  ],
  rows: [
    runRow(HOLD, 'raw', null),
    runRow(NEEDS_PATH, 'raw', null),
    runRow(FREE, 'raw', null),
    runRow(DONE, 'processed', 0.182),
  ],
  total: 4,
  truncated: false,
}

function pendingItem(path: string, blocked: string | null): PendingMeasurement {
  return {
    path,
    name: path,
    type: 'sim_run',
    selector: 'md',
    plugin: 'trajectory_summary',
    data_path: { field: 'data_path', value: null, display: null, error: null },
    blocked,
  }
}

const pending: ListPage<PendingMeasurement> = {
  items: [pendingItem(HOLD, 'rollback_hold'), pendingItem(NEEDS_PATH, 'needs_path'), pendingItem(FREE, null)],
  total: 3,
  limit: 500,
  offset: 0,
}

const presets: PresetList = {
  profile_id: 'computational-sim',
  items: [
    {
      id: 'runs_by_kind',
      title: { ko: '종류별 런 수', en: 'Runs by kind' },
      description: null,
      kind: 'table',
      params: [],
      view: { type: 'bar', x: 'kind', y: 'runs' },
    },
  ],
}

const byKind: PresetResult = {
  kind: 'table',
  columns: [
    { key: 'kind', label: 'kind', type: 'enum', note: false },
    { key: 'runs', label: 'runs', type: 'number', note: false },
  ],
  rows: [['md', 4]],
  total: 1,
  truncated: false,
  view: { type: 'bar', x: 'kind', y: 'runs' },
}

function job(key: string): Job {
  return {
    id: `job-${key}`,
    kind: 'analyze',
    key,
    state: 'queued',
    deduplicated: false,
    created_at: '2026-12-06T10:12:00+09:00',
    started_at: null,
    finished_at: null,
    batch_ids: [],
    result: null,
    error: null,
  }
}

function setup(routes: Routes = {}, options: { status?: Parameters<typeof statusFixture>[0]; raw?: boolean } = {}) {
  const api = mockApi({
    'GET /api/tables/types': json(types),
    'POST /api/tables/query': json(table),
    'GET /api/profiles/:id': json(profile),
    'GET /api/measurements/pending': json(pending),
    'GET /api/tables/presets': json(presets),
    'POST /api/tables/presets/:id/run': json(byKind),
    'POST /api/measurements/run': (request) =>
      json({ jobs: (request.body as { paths: string[] }).paths.map(job), rejected: [] }, { status: 202 }),
    ...routes,
  })
  const client = createTestQueryClient()
  const capabilities = capabilitiesFixture()
  if (options.raw === false) capabilities.roots.raw = { mounted: false, host_display: null }
  seedShell(client, statusFixture(options.status), capabilities)
  const rendered = renderRoutes([{ path: '/tables', Component: Tables }], { client, path: '/tables?type=sim_run' })
  return { api, ...rendered }
}

function rowOf(name: string): HTMLElement {
  return screen.getByRole('row', { name: `Details of ${name}` })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Tables page', () => {
  it('test_table_rollback_hold_row_runs_after_confirm_and_needs_path_row_disabled', async () => {
    const user = userEvent.setup()
    const { api } = setup()
    await screen.findByRole('row', { name: 'Details of SIM-261113-01' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))

    const needsPath = within(rowOf('SIM-261113-02')).getByRole('button', { name: 'Run analysis' })
    await waitFor(() => expect(needsPath).toBeDisabled())
    expect(needsPath).toHaveAttribute('title', 'Enter the raw data path first.')
    expect(within(rowOf('SIM-261113-02')).getByText('Enter the raw data path first.')).toBeInTheDocument()
    // A processed row has no run button.
    expect(within(rowOf('SIM-261112-01')).queryByRole('button', { name: 'Run analysis' })).not.toBeInTheDocument()

    const hold = within(rowOf('SIM-261113-01')).getByRole('button', { name: 'Run analysis' })
    expect(hold).toBeEnabled()
    await user.click(hold)
    const dialog = await screen.findByRole('dialog', { name: 'Run a rolled-back analysis again?' })
    expect(dialog).toHaveTextContent('SIM-261113-01')
    expect(api.calls('POST /api/measurements/run')).toHaveLength(0)
    await user.click(within(dialog).getByRole('button', { name: 'Run analysis' }))
    await waitFor(() => expect(api.calls('POST /api/measurements/run')).toHaveLength(1))
    expect(api.last('POST /api/measurements/run')?.body).toEqual({ paths: [HOLD] })
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Run a rolled-back analysis again?' })).not.toBeInTheDocument(),
    )
  })

  it('test_tables_unblocked_row_runs_without_confirmation_and_reports_rejected', async () => {
    const user = userEvent.setup()
    const { api } = setup({
      'POST /api/measurements/run': json(
        { jobs: [], rejected: [{ path: FREE, code: 'raw_not_found' }] },
        { status: 202 },
      ),
    })
    await screen.findByRole('row', { name: 'Details of SIM-261113-03' })
    const button = within(rowOf('SIM-261113-03')).getByRole('button', { name: 'Run analysis' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))
    await user.click(button)
    await waitFor(() => expect(api.last('POST /api/measurements/run')?.body).toEqual({ paths: [FREE] }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('test_tables_selected_rows_run_together', async () => {
    const user = userEvent.setup()
    const { api } = setup()
    await screen.findByRole('row', { name: 'Details of SIM-261113-03' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))
    expect(screen.queryByRole('checkbox', { name: 'Select SIM-261113-02 for analysis' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Select SIM-261113-03 for analysis' }))
    await user.click(screen.getByRole('checkbox', { name: 'Select SIM-261113-01 for analysis' }))
    await user.click(screen.getByRole('button', { name: 'Run analysis on 2 selected' }))
    const dialog = await screen.findByRole('dialog', { name: 'Run a rolled-back analysis again?' })
    await user.click(within(dialog).getByRole('button', { name: 'Run analysis' }))
    await waitFor(() => expect(api.last('POST /api/measurements/run')?.body).toEqual({ paths: [FREE, HOLD] }))
  })

  it('test_tables_missing_raw_mount_disables_run_with_reason', async () => {
    setup({}, { raw: false })
    await screen.findByRole('row', { name: 'Details of SIM-261113-03' })
    const button = within(rowOf('SIM-261113-03')).getByRole('button', { name: 'Run analysis' })
    expect(button).toBeDisabled()
    expect(button.getAttribute('title')).toMatch(/raw data/i)
  })

  it('test_tables_no_active_profile_keeps_type_tables_and_shows_profile_notice', async () => {
    const { api } = setup({}, { status: { active_profile: null } })
    expect(await screen.findByRole('row', { name: 'Details of SIM-261113-01' })).toBeInTheDocument()
    expect(screen.getByText(/Presets are off/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Choose a profile' })).toHaveAttribute('href', '/settings?tab=profiles')
    expect(screen.getAllByRole('tab')).toHaveLength(1)
    expect(api.calls('GET /api/tables/presets')).toHaveLength(0)
    expect(within(rowOf('SIM-261113-01')).queryByRole('button', { name: 'Run analysis' })).not.toBeInTheDocument()
  })

  it('test_tables_preset_tab_sets_url_and_draws_result', async () => {
    const user = userEvent.setup()
    const { router } = setup()
    await user.click(await screen.findByRole('tab', { name: 'Runs by kind' }))
    expect(new URLSearchParams(router.state.location.search).get('preset')).toBe('runs_by_kind')
    expect(await screen.findByRole('img', { name: 'runs by kind' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'By type' }))
    expect(new URLSearchParams(router.state.location.search).get('type')).toBe('sim_run')
  })

  it('test_tables_type_select_lists_labels_counts_and_undeclared_types', async () => {
    const user = userEvent.setup()
    const { api, router } = setup()
    const select = await screen.findByRole('combobox', { name: 'Note type' })
    expect(
      within(select)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Simulation run (4)', 'web_clip · not declared (1)'])
    await user.selectOptions(select, 'web_clip')
    expect(new URLSearchParams(router.state.location.search).get('type')).toBe('web_clip')
    await waitFor(() =>
      expect(api.calls('POST /api/tables/query').map((call) => (call.body as TableQuery).type)).toContain('web_clip'),
    )
    expect(api.calls('POST /api/tables/query')[0]?.body).toEqual({ type: 'sim_run', limit: 5000 })
  })

  it('test_tables_truncated_result_requeries_with_server_filters', async () => {
    const user = userEvent.setup()
    const { api } = setup({
      'POST /api/tables/query': (request) =>
        json({ ...table, truncated: (request.body as TableQuery).filters === undefined }),
    })
    expect(await screen.findByText(/Only the first 5,000 rows were loaded/)).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'rmsd_mean')
    await user.type(screen.getByRole('spinbutton', { name: 'Minimum of Mean RMSD' }), '0.1')
    await waitFor(() =>
      expect(api.last('POST /api/tables/query')?.body).toEqual({
        type: 'sim_run',
        limit: 5000,
        filters: [{ field: 'rmsd_mean', op: 'ge', value: 0.1 }],
      }),
    )
    // The screen filter still applies to the returned rows.
    await waitFor(() => expect(screen.queryByRole('row', { name: 'Details of SIM-261113-01' })).not.toBeInTheDocument())
    expect(rowOf('SIM-261112-01')).toBeInTheDocument()
  })

  it('test_tables_row_click_opens_result_drawer', async () => {
    const user = userEvent.setup()
    setup({
      'GET /api/measurements/result': json({
        path: DONE,
        name: 'SIM-261112-01',
        state: 'processed',
        quality: 'ok',
        quality_reasons: [],
        fields: [{ key: 'rmsd_mean', value: 0.182, unit: 'nm' }],
        plots: [],
        data_path: {
          field: 'data_path',
          value: 'apoe-fh/c36_clust5_4.csv',
          display: './raw/apoe-fh/c36_clust5_4.csv',
          error: null,
        },
        last_run: null,
      }),
    })
    await screen.findByRole('row', { name: 'Details of SIM-261112-01' })
    await user.click(within(rowOf('SIM-261112-01')).getByText('0.182'))
    const drawer = await screen.findByRole('dialog', { name: 'SIM-261112-01' })
    expect(await within(drawer).findByText('./raw/apoe-fh/c36_clust5_4.csv')).toBeInTheDocument()
  })

  it('test_tables_kpi_router_state_filters_rows_on_open', async () => {
    mockApi({
      'GET /api/tables/types': json(types),
      'POST /api/tables/query': json(table),
      'GET /api/profiles/:id': json(profile),
      'GET /api/measurements/pending': json(pending),
      'GET /api/tables/presets': json(presets),
    })
    const client = createTestQueryClient()
    seedShell(client)
    const { router } = renderRoutes(
      [
        { path: '/', element: null },
        { path: '/tables', Component: Tables },
      ],
      { client },
    )
    const state: TablesRouteState = { filters: [{ field: 'status', value: { kind: 'enum', anyOf: ['processed'] } }] }
    await act(() => router.navigate('/tables?type=sim_run', { state }))
    expect(await screen.findByRole('row', { name: 'Details of SIM-261112-01' })).toBeInTheDocument()
    expect(screen.queryByRole('row', { name: 'Details of SIM-261113-01' })).not.toBeInTheDocument()
  })
})
