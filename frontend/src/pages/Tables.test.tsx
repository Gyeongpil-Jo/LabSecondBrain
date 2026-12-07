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

const HOLD = '20_Measurements/Raman/Raman-261007-01.md'
const NEEDS_PATH = '20_Measurements/Raman/Raman-261007-02.md'
const FREE = '20_Measurements/Raman/Raman-261007-03.md'
const DONE = '20_Measurements/Raman/Raman-261006-01.md'

const types: { items: TableTypeInfo[] } = {
  items: [
    { type: 'measurement', label: { ko: '측정', en: 'Measurement' }, profile_id: 'evidence-lab', count: 4 },
    { type: 'web_clip', label: null, profile_id: null, count: 1 },
  ],
}

const profile: ProfileDetail = {
  id: 'evidence-lab',
  name: { ko: '증거 연구실', en: 'Evidence lab' },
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
      measurement: {
        status_enum: null,
        status_colors: { raw: '3', processed: '4' },
        fields: [
          { key: 'technique', type: 'enum', values: ['Raman', 'PL'] },
          { key: 'status', type: 'enum', values: ['raw', 'processed'] },
        ],
      },
    },
    analysis: {
      entity: 'measurement',
      selector_field: 'technique',
      state_field: 'status',
      pending_value: 'raw',
      done_value: 'processed',
      quality_field: 'quality',
      data_path_field: 'raw_path',
    },
  },
}

function measurementRow(path: string, status: string, peak: number | null) {
  const name = path.split('/').at(-1)?.replace(/\.md$/, '') ?? path
  return { path, name, type: 'measurement', values: { technique: 'Raman', status, peak_position: peak } }
}

const table: TableResult = {
  columns: [
    { key: 'technique', type: 'enum', label: { ko: '기법', en: 'Technique' }, unit: null, declared: true },
    { key: 'status', type: 'enum', label: { ko: '상태', en: 'Status' }, unit: null, declared: true },
    { key: 'peak_position', type: 'number', label: { ko: '피크', en: 'Peak' }, unit: 'cm^-1', declared: true },
  ],
  rows: [
    measurementRow(HOLD, 'raw', null),
    measurementRow(NEEDS_PATH, 'raw', null),
    measurementRow(FREE, 'raw', null),
    measurementRow(DONE, 'processed', 1582.4),
  ],
  total: 4,
  truncated: false,
}

function pendingItem(path: string, blocked: string | null): PendingMeasurement {
  return {
    path,
    name: path,
    type: 'measurement',
    selector: 'Raman',
    plugin: 'raman_spectrum',
    data_path: { field: 'raw_path', value: null, display: null, error: null },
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
  profile_id: 'evidence-lab',
  items: [
    {
      id: 'measurements_by_technique',
      title: { ko: '기법별 측정', en: 'Measurements by technique' },
      description: null,
      kind: 'table',
      params: [],
      view: { type: 'bar', x: 'technique', y: 'measurements' },
    },
  ],
}

const byTechnique: PresetResult = {
  kind: 'table',
  columns: [
    { key: 'technique', label: 'technique', type: 'enum', note: false },
    { key: 'measurements', label: 'measurements', type: 'number', note: false },
  ],
  rows: [['Raman', 4]],
  total: 1,
  truncated: false,
  view: { type: 'bar', x: 'technique', y: 'measurements' },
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
    'POST /api/tables/presets/:id/run': json(byTechnique),
    'POST /api/measurements/run': (request) =>
      json({ jobs: (request.body as { paths: string[] }).paths.map(job), rejected: [] }, { status: 202 }),
    ...routes,
  })
  const client = createTestQueryClient()
  const capabilities = capabilitiesFixture()
  if (options.raw === false) capabilities.roots.raw = { mounted: false, host_display: null }
  seedShell(client, statusFixture(options.status), capabilities)
  const rendered = renderRoutes([{ path: '/tables', Component: Tables }], { client, path: '/tables?type=measurement' })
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
    await screen.findByRole('row', { name: 'Details of Raman-261007-01' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))

    const needsPath = within(rowOf('Raman-261007-02')).getByRole('button', { name: 'Run analysis' })
    await waitFor(() => expect(needsPath).toBeDisabled())
    expect(needsPath).toHaveAttribute('title', 'Enter the raw data path first.')
    expect(within(rowOf('Raman-261007-02')).getByText('Enter the raw data path first.')).toBeInTheDocument()
    // A processed row has no run button.
    expect(within(rowOf('Raman-261006-01')).queryByRole('button', { name: 'Run analysis' })).not.toBeInTheDocument()

    const hold = within(rowOf('Raman-261007-01')).getByRole('button', { name: 'Run analysis' })
    expect(hold).toBeEnabled()
    await user.click(hold)
    const dialog = await screen.findByRole('dialog', { name: 'Run a rolled-back analysis again?' })
    expect(dialog).toHaveTextContent('Raman-261007-01')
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
    await screen.findByRole('row', { name: 'Details of Raman-261007-03' })
    const button = within(rowOf('Raman-261007-03')).getByRole('button', { name: 'Run analysis' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))
    await user.click(button)
    await waitFor(() => expect(api.last('POST /api/measurements/run')?.body).toEqual({ paths: [FREE] }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('test_tables_selected_rows_run_together', async () => {
    const user = userEvent.setup()
    const { api } = setup()
    await screen.findByRole('row', { name: 'Details of Raman-261007-03' })
    await waitFor(() => expect(api.calls('GET /api/measurements/pending')).toHaveLength(1))
    expect(screen.queryByRole('checkbox', { name: 'Select Raman-261007-02 for analysis' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Select Raman-261007-03 for analysis' }))
    await user.click(screen.getByRole('checkbox', { name: 'Select Raman-261007-01 for analysis' }))
    await user.click(screen.getByRole('button', { name: 'Run analysis on 2 selected' }))
    const dialog = await screen.findByRole('dialog', { name: 'Run a rolled-back analysis again?' })
    await user.click(within(dialog).getByRole('button', { name: 'Run analysis' }))
    await waitFor(() => expect(api.last('POST /api/measurements/run')?.body).toEqual({ paths: [FREE, HOLD] }))
  })

  it('test_tables_missing_raw_mount_disables_run_with_reason', async () => {
    setup({}, { raw: false })
    await screen.findByRole('row', { name: 'Details of Raman-261007-03' })
    const button = within(rowOf('Raman-261007-03')).getByRole('button', { name: 'Run analysis' })
    expect(button).toBeDisabled()
    expect(button.getAttribute('title')).toMatch(/raw data/i)
  })

  it('test_tables_no_active_profile_keeps_type_tables_and_shows_profile_notice', async () => {
    const { api } = setup({}, { status: { active_profile: null } })
    expect(await screen.findByRole('row', { name: 'Details of Raman-261007-01' })).toBeInTheDocument()
    expect(screen.getByText(/Presets are off/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Choose a profile' })).toHaveAttribute('href', '/settings?tab=profiles')
    expect(screen.getAllByRole('tab')).toHaveLength(1)
    expect(api.calls('GET /api/tables/presets')).toHaveLength(0)
    expect(within(rowOf('Raman-261007-01')).queryByRole('button', { name: 'Run analysis' })).not.toBeInTheDocument()
  })

  it('test_tables_preset_tab_sets_url_and_draws_result', async () => {
    const user = userEvent.setup()
    const { router } = setup()
    await user.click(await screen.findByRole('tab', { name: 'Measurements by technique' }))
    expect(new URLSearchParams(router.state.location.search).get('preset')).toBe('measurements_by_technique')
    expect(await screen.findByRole('img', { name: 'measurements by technique' })).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'By type' }))
    expect(new URLSearchParams(router.state.location.search).get('type')).toBe('measurement')
  })

  it('test_tables_type_select_lists_labels_counts_and_undeclared_types', async () => {
    const user = userEvent.setup()
    const { api, router } = setup()
    const select = await screen.findByRole('combobox', { name: 'Note type' })
    expect(
      within(select)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Measurement (4)', 'web_clip · not declared (1)'])
    await user.selectOptions(select, 'web_clip')
    expect(new URLSearchParams(router.state.location.search).get('type')).toBe('web_clip')
    await waitFor(() =>
      expect(api.calls('POST /api/tables/query').map((call) => (call.body as TableQuery).type)).toContain('web_clip'),
    )
    expect(api.calls('POST /api/tables/query')[0]?.body).toEqual({ type: 'measurement', limit: 5000 })
  })

  it('test_tables_truncated_result_requeries_with_server_filters', async () => {
    const user = userEvent.setup()
    const { api } = setup({
      'POST /api/tables/query': (request) =>
        json({ ...table, truncated: (request.body as TableQuery).filters === undefined }),
    })
    expect(await screen.findByText(/Only the first 5,000 rows were loaded/)).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'peak_position')
    await user.type(screen.getByRole('spinbutton', { name: 'Minimum of Peak' }), '1500')
    await waitFor(() =>
      expect(api.last('POST /api/tables/query')?.body).toEqual({
        type: 'measurement',
        limit: 5000,
        filters: [{ field: 'peak_position', op: 'ge', value: 1500 }],
      }),
    )
    // The screen filter still applies to the returned rows.
    await waitFor(() =>
      expect(screen.queryByRole('row', { name: 'Details of Raman-261007-01' })).not.toBeInTheDocument(),
    )
    expect(rowOf('Raman-261006-01')).toBeInTheDocument()
  })

  it('test_tables_row_click_opens_result_drawer', async () => {
    const user = userEvent.setup()
    setup({
      'GET /api/measurements/result': json({
        path: DONE,
        name: 'Raman-261006-01',
        state: 'processed',
        quality: 'ok',
        quality_reasons: [],
        fields: [{ key: 'peak_position', value: 1582.4, unit: 'cm^-1' }],
        plots: [],
        data_path: { field: 'raw_path', value: 'a.csv', display: './raw/a.csv', error: null },
        last_run: null,
      }),
    })
    await screen.findByRole('row', { name: 'Details of Raman-261006-01' })
    await user.click(within(rowOf('Raman-261006-01')).getByText('1582.4'))
    const drawer = await screen.findByRole('dialog', { name: 'Raman-261006-01' })
    expect(await within(drawer).findByText('./raw/a.csv')).toBeInTheDocument()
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
    await act(() => router.navigate('/tables?type=measurement', { state }))
    expect(await screen.findByRole('row', { name: 'Details of Raman-261006-01' })).toBeInTheDocument()
    expect(screen.queryByRole('row', { name: 'Details of Raman-261007-01' })).not.toBeInTheDocument()
  })
})
