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
    { key: 'source', label: 'Linked from', type: 'text', note: true },
    { key: 'type', label: 'Type', type: 'text', note: false },
    { key: 'kind', label: 'Link', type: 'text', note: false },
  ],
  rows: [
    [{ name: 'AN-261012-01', path: '50_Analysis/AN-261012-01.md' }, 'analysis', 'body'],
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
    const link = await screen.findByRole('link', { name: 'AN-261012-01' })
    expect(link).toHaveAttribute('href', '/workspace?path=50_Analysis%2FAN-261012-01.md')
    const ghost = screen.getByText('Ghost note')
    expect(ghost.closest('a')).toBeNull()
    expect(ghost).toHaveAttribute('data-unresolved', 'true')
    // Columns keep the server's order.
    expect(screen.getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Linked from',
      'Type',
      'Link',
    ])
  })

  it('test_preset_runs_at_once_when_required_params_have_defaults', async () => {
    const api = mockApi({ 'POST /api/tables/presets/:id/run': json(backlinks) })
    renderWithProviders(
      <PresetPanel
        preset={preset({
          params: [
            param({ name: 'concept', type: 'note', required: true, default: 'Graphene', note_types: ['concept'] }),
            param({ name: 'limit', type: 'integer', default: 20, min: 1, max: 100 }),
          ],
        })}
      />,
    )
    await screen.findByRole('link', { name: 'AN-261012-01' })
    expect(api.calls('POST /api/tables/presets/:id/run')[0]?.body).toEqual({
      params: { concept: 'Graphene', limit: 20 },
    })
    expect(screen.getByRole('spinbutton', { name: 'limit' })).toHaveAttribute('min', '1')
  })

  it('test_preset_waits_for_missing_required_param_then_runs', async () => {
    const user = userEvent.setup()
    const api = mockApi({ 'POST /api/tables/presets/:id/run': json(backlinks) })
    renderWithProviders(
      <PresetPanel
        preset={preset({
          params: [param({ name: 'max_l', label: { ko: '최대 L', en: 'Max L' }, type: 'number', required: true })],
        })}
      />,
    )
    expect(screen.getByText('Fill in the required parameters and run.')).toBeInTheDocument()
    const run = screen.getByRole('button', { name: 'Run' })
    expect(run).toBeDisabled()
    await user.type(screen.getByRole('spinbutton', { name: /Max L/ }), '499')
    await user.click(run)
    await screen.findByRole('link', { name: 'AN-261012-01' })
    expect(api.calls('POST /api/tables/presets/:id/run').map((call) => call.body)).toEqual([{ params: { max_l: 499 } }])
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
    client.setQueryData(keys.presets(), { profile_id: 'evidence-lab', items: [] })
    await waitFor(() => expect(client.getQueryState(keys.presets())?.isInvalidated).toBe(true))
  })

  it('test_preset_bar_view_draws_chart_above_table_and_reports_truncation', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'table',
        columns: [
          { key: 'technique', label: 'technique', type: 'enum', note: false },
          { key: 'measurements', label: 'measurements', type: 'number', note: false },
        ],
        rows: [
          ['Raman', 12],
          ['PL', 3],
        ],
        total: 2,
        truncated: true,
        view: { type: 'bar', x: 'technique', y: 'measurements' },
      } satisfies PresetResult),
    })
    renderWithProviders(<PresetPanel preset={preset({ kind: 'table' })} />)
    const chart = await screen.findByRole('img', { name: 'measurements by technique' })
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
        root: '10_Samples/S-261006-01.md',
        graph: {
          profile_id: 'evidence-lab',
          columns: [{ type: 'sample', label: { ko: '시료', en: 'Sample' } }],
          nodes: [
            {
              path: '10_Samples/S-261006-01.md',
              name: 'S-261006-01',
              type: 'sample',
              title: 'S-261006-01',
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
    expect(within(table).getByRole('link', { name: 'S-261006-01' })).toBeInTheDocument()
    expect(within(table).getByText('Sample')).toBeInTheDocument()
    expect(within(table).getByText('ok')).toHaveAttribute('data-color', '4')
    expect(screen.getByRole('link', { name: 'Open in Lineage' })).toHaveAttribute(
      'href',
      '/lineage?root=10_Samples%2FS-261006-01.md',
    )
  })

  it('test_preset_lineage_canvas_is_read_only', async () => {
    mockApi({
      'POST /api/tables/presets/:id/run': json({
        kind: 'lineage',
        root: 'a.md',
        graph: {
          profile_id: 'evidence-lab',
          columns: [{ type: 'sample', label: { ko: '시료', en: 'Sample' } }],
          nodes: [{ path: 'a.md', name: 'A', type: 'sample', title: 'A', status: null, color: null, column: 0 }],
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
