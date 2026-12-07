import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { ParamDef, PresetInfo, PresetResult } from '@/api/types'
import { renderWithProviders } from '@/components/shell/testing'
import { PresetPanel, paramPayload } from '@/components/tables/PresetPanel'
import { initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

function param(overrides: Partial<ParamDef>): ParamDef {
  return {
    name: 'p',
    label: null,
    type: 'text',
    default: null,
    required: false,
    values: null,
    note_types: null,
    min: null,
    max: null,
    ...overrides,
  }
}

function preset(overrides: Partial<PresetInfo> = {}): PresetInfo {
  return {
    id: 'concept_backlinks',
    title: { ko: '개념 역링크', en: 'Concept backlinks' },
    description: null,
    kind: 'backlinks',
    params: [],
    view: null,
    ...overrides,
  }
}

const backlinks: PresetResult = {
  kind: 'backlinks',
  columns: [
    { key: 'note', label: 'note', type: 'link', note: true },
    { key: 'type', label: 'type', type: 'text', note: false },
    { key: 'link', label: 'link', type: 'text', note: false },
  ],
  rows: [
    [{ name: 'SAN-261115-01', path: '35_Sim_Analysis/SAN-261115-01.md' }, 'sim_analysis', 'body'],
    [{ name: 'Ghost note', path: null }, 'idea', 'property:topics'],
  ],
  total: 2,
  truncated: false,
  view: null,
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('PresetPanel', () => {
  it('test_preset_note_cells_render_links_and_null_path_as_unresolved', async () => {
    mockApi({ 'POST /api/tables/presets/:id/run': json(backlinks) })
    renderWithProviders(<PresetPanel preset={preset()} />)
    const link = await screen.findByRole('link', { name: 'SAN-261115-01' })
    expect(link).toHaveAttribute('href', '/workspace?path=35_Sim_Analysis%2FSAN-261115-01.md')
    const ghost = screen.getByText('Ghost note')
    expect(ghost.closest('a')).toBeNull()
    expect(ghost).toHaveAttribute('data-unresolved', 'true')
    // Columns keep the server's order.
    expect(screen.getAllByRole('columnheader').map((header) => header.textContent)).toEqual(['note', 'type', 'link'])
  })

  it('test_preset_runs_at_once_when_required_params_have_defaults', async () => {
    const api = mockApi({ 'POST /api/tables/presets/:id/run': json(backlinks) })
    renderWithProviders(
      <PresetPanel
        preset={preset({
          params: [
            param({ name: 'concept', type: 'note', required: true, default: 'RMSD', note_types: ['concept'] }),
            param({ name: 'limit', type: 'integer', default: 20, min: 1, max: 100 }),
          ],
        })}
      />,
    )
    await screen.findByRole('link', { name: 'SAN-261115-01' })
    expect(api.calls('POST /api/tables/presets/:id/run')[0]?.body).toEqual({
      params: { concept: 'RMSD', limit: 20 },
    })
    expect(screen.getByRole('spinbutton', { name: 'limit' })).toHaveAttribute('min', '1')
  })

  it('test_preset_waits_for_missing_required_param_then_runs', async () => {
    const user = userEvent.setup()
    const api = mockApi({ 'POST /api/tables/presets/:id/run': json(backlinks) })
    renderWithProviders(
      <PresetPanel
        preset={preset({
          params: [
            param({
              name: 'max_walltime',
              label: { ko: '최대 실행 시간', en: 'Max walltime' },
              type: 'number',
              required: true,
            }),
          ],
        })}
      />,
    )
    expect(screen.getByText('Fill in the required parameters and run.')).toBeInTheDocument()
    const run = screen.getByRole('button', { name: 'Run' })
    expect(run).toBeDisabled()
    await user.type(screen.getByRole('spinbutton', { name: /Max walltime/ }), '499')
    await user.click(run)
    await screen.findByRole('link', { name: 'SAN-261115-01' })
    expect(api.calls('POST /api/tables/presets/:id/run').map((call) => call.body)).toEqual([
      { params: { max_walltime: 499 } },
    ])
  })

  it('test_preset_param_invalid_attaches_message_to_that_input', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': envelope(422, 'param_invalid', { details: { param: 'concept' } }),
    })
    renderWithProviders(
      <PresetPanel preset={preset({ params: [param({ name: 'concept', type: 'text', default: 'Nope' })] })} />,
    )
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('A parameter is not valid.')
    expect(screen.getByRole('textbox', { name: 'concept' })).toHaveAttribute('aria-invalid', 'true')
  })

  it('test_preset_query_timeout_offers_run_again', async () => {
    const user = userEvent.setup()
    const api = mockApi({ 'POST /api/tables/presets/:id/run': envelope(504, 'query_timeout') })
    renderWithProviders(<PresetPanel preset={preset()} />)
    await user.click(await screen.findByRole('button', { name: 'Run again' }))
    await waitFor(() => expect(api.calls('POST /api/tables/presets/:id/run')).toHaveLength(2))
  })

  it('test_preset_not_found_reloads_preset_list', async () => {
    mockApi({ 'POST /api/tables/presets/:id/run': envelope(404, 'preset_not_found') })
    const { client } = renderWithProviders(<PresetPanel preset={preset()} />)
    client.setQueryData(keys.presets(), { profile_id: 'computational-sim', items: [] })
    await waitFor(() => expect(client.getQueryState(keys.presets())?.isInvalidated).toBe(true))
  })

  it('test_preset_bar_view_draws_chart_above_table_and_reports_truncation', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'table',
        columns: [
          { key: 'kind', label: 'kind', type: 'enum', note: false },
          { key: 'runs', label: 'runs', type: 'number', note: false },
        ],
        rows: [
          ['md', 12],
          ['mc', 3],
        ],
        total: 2,
        truncated: true,
        view: { type: 'bar', x: 'kind', y: 'runs' },
      } satisfies PresetResult),
    })
    renderWithProviders(<PresetPanel preset={preset({ kind: 'table' })} />)
    const chart = await screen.findByRole('img', { name: 'runs by kind' })
    expect(chart.querySelectorAll('rect.bar')).toHaveLength(2)
    const table = screen.getByRole('table')
    expect(chart.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByRole('status')).toHaveTextContent('The result was cut at 2 rows.')
  })

  it('test_preset_table_header_sort_keeps_blank_last', async () => {
    const user = userEvent.setup()
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'sql',
        columns: [
          { key: 'note', label: 'note', type: 'text', note: true },
          { key: 'n', label: 'n', type: 'number', note: false },
        ],
        rows: [
          [{ name: 'B', path: 'B.md' }, 2],
          [{ name: 'A', path: 'A.md' }, null],
          [{ name: 'C', path: 'C.md' }, 5],
        ],
        total: 3,
        truncated: false,
        view: null,
      } satisfies PresetResult),
    })
    renderWithProviders(<PresetPanel preset={preset({ kind: 'sql' })} />)
    await screen.findByRole('link', { name: 'B' })
    const names = () =>
      within(screen.getByRole('table'))
        .getAllByRole('link')
        .map((link) => link.textContent)
    const header = () => within(screen.getAllByRole('columnheader')[1] as HTMLElement).getByRole('button')
    await user.click(header())
    expect(names()).toEqual(['B', 'C', 'A'])
    await user.click(header())
    expect(names()).toEqual(['C', 'B', 'A'])
    expect(screen.getAllByRole('columnheader')[1]).toHaveAttribute('aria-sort', 'descending')
  })

  it('test_preset_lineage_lists_nodes_and_links_to_lineage', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'lineage',
        root: '17_Systems/SYS-001.md',
        graph: {
          profile_id: 'computational-sim',
          columns: [{ type: 'system', label: { ko: '계', en: 'System' } }],
          nodes: [
            {
              path: '17_Systems/SYS-001.md',
              name: 'SYS-001',
              type: 'system',
              title: 'SYS-001',
              status: 'ok',
              color: '4',
              column: 0,
            },
          ],
          edges: [],
          missing: [],
          truncated: false,
        },
      } satisfies PresetResult),
    })
    renderWithProviders(<PresetPanel preset={preset({ kind: 'lineage' })} />)
    expect(await screen.findByTestId('lineage-canvas')).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(within(table).getByRole('link', { name: 'SYS-001' })).toBeInTheDocument()
    expect(within(table).getByText('System')).toBeInTheDocument()
    expect(within(table).getByText('ok')).toHaveAttribute('data-color', '4')
    expect(screen.getByRole('link', { name: 'Open in Lineage' })).toHaveAttribute(
      'href',
      '/lineage?root=17_Systems%2FSYS-001.md',
    )
  })

  it('test_preset_lineage_canvas_is_read_only', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'lineage',
        root: 'a.md',
        graph: {
          profile_id: 'computational-sim',
          columns: [{ type: 'system', label: { ko: '계', en: 'System' } }],
          nodes: [{ path: 'a.md', name: 'A', type: 'system', title: 'A', status: null, color: null, column: 0 }],
          edges: [],
          missing: [],
          truncated: false,
        },
      } satisfies PresetResult),
    })
    renderWithProviders(<PresetPanel preset={preset({ kind: 'lineage' })} />)
    const canvas = await screen.findByTestId('lineage-canvas')
    await waitFor(() => expect(canvas.querySelector('.react-flow__node')).not.toBeNull())
    const node = canvas.querySelector('.react-flow__node')
    expect(node).not.toHaveClass('draggable')
    expect(node).not.toHaveClass('selectable')
  })

  it('test_param_payload_types_numbers_and_skips_empty', () => {
    const params = [param({ name: 'a', type: 'number' }), param({ name: 'b', type: 'text' }), param({ name: 'c' })]
    expect(paramPayload(params, { a: '1.5', b: ' x ', c: '' })).toEqual({ a: 1.5, b: 'x' })
  })
})
