import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Job, MeasurementResult, NoteDoc, TableRow } from '@/api/types'
import { renderWithProviders, seedShell } from '@/components/shell/testing'
import { ResultDrawer, orderPlots } from '@/components/tables/ResultDrawer'
import type { AnalysisBlock } from '@/lib/columns'
import { getUi, initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

const PATH = '20_Measurements/Raman/Raman-261007-01.md'
const analysis: AnalysisBlock = {
  entity: 'measurement',
  stateField: 'status',
  pendingValue: 'raw',
  doneValue: 'processed',
  qualityField: 'quality',
}
const measurementRow: TableRow = {
  path: PATH,
  name: 'Raman-261007-01',
  type: 'measurement',
  values: { status: 'processed' },
}

function result(overrides: Partial<MeasurementResult> = {}): MeasurementResult {
  return {
    path: PATH,
    name: 'Raman-261007-01',
    state: 'processed',
    quality: 'check',
    quality_reasons: ['baseline drift above threshold'],
    fields: [
      { key: 'peak_position', value: 1582.4, unit: 'cm^-1' },
      { key: 'intensity_ratio', value: null, unit: null },
    ],
    plots: [
      { name: 'fit.png', path: '90_Attachments/analysis/fit.png' },
      { name: 'quicklook.png', path: '90_Attachments/analysis/quicklook.png' },
    ],
    data_path: { field: 'raw_path', value: 'raman/s1.csv', display: './sample_raw_data/raman/s1.csv', error: null },
    last_run: {
      id: 'r1',
      plugin_id: 'raman_spectrum',
      origin: 'human_triggered',
      started_at: '2026-12-06T10:12:00+09:00',
      duration_ms: 812,
      outcome: 'written',
      error_code: null,
      batch_id: 'b-42',
    },
    ...overrides,
  }
}

const job: Job = {
  id: 'j1',
  kind: 'analyze',
  key: PATH,
  state: 'queued',
  deduplicated: false,
  created_at: '2026-12-06T10:12:00+09:00',
  started_at: null,
  finished_at: null,
  batch_ids: [],
  result: null,
  error: null,
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('ResultDrawer', () => {
  it('test_plots_order_puts_quicklook_first', () => {
    expect(orderPlots(result().plots).map((plot) => plot.name)).toEqual(['quicklook.png', 'fit.png'])
  })

  it('test_result_drawer_shows_state_fields_plots_data_path_and_rollback_link', async () => {
    const user = userEvent.setup()
    mockApi({ 'GET /api/measurements/result': json(result()) })
    renderWithProviders(
      <ResultDrawer
        row={measurementRow}
        onClose={() => undefined}
        analysis={analysis}
        statusColors={{ processed: '4' }}
        analysisGate={null}
      />,
    )
    const drawer = await screen.findByRole('dialog', { name: 'Raman-261007-01' })
    expect(await within(drawer).findByText('peak_position')).toBeInTheDocument()
    expect(within(drawer).getByText('processed')).toHaveAttribute('data-color', '4')
    expect(within(drawer).getByText('baseline drift above threshold')).toBeInTheDocument()
    const images = within(drawer).getAllByRole('img')
    expect(images.map((image) => image.getAttribute('src'))).toEqual([
      '/api/attachments/file?path=90_Attachments%2Fanalysis%2Fquicklook.png',
      '/api/attachments/file?path=90_Attachments%2Fanalysis%2Ffit.png',
    ])
    expect(within(drawer).getByText('./sample_raw_data/raman/s1.csv')).toBeInTheDocument()
    expect(within(drawer).getByText('812 ms')).toBeInTheDocument()
    await user.click(within(drawer).getByRole('button', { name: 'Rollback preview' }))
    expect(getUi().modal).toEqual({ kind: 'rollbackPreview', batchId: 'b-42' })
  })

  it('test_result_drawer_without_plots_or_run_says_so_and_shows_path_error', async () => {
    mockApi({
      'GET /api/measurements/result': json(
        result({
          state: 'raw',
          plots: [],
          last_run: null,
          data_path: { field: 'raw_path', value: '', display: null, error: 'raw_missing' },
        }),
      ),
    })
    renderWithProviders(
      <ResultDrawer row={measurementRow} onClose={() => undefined} analysis={analysis} analysisGate={null} />,
    )
    expect(await screen.findByText('No plots')).toBeInTheDocument()
    expect(screen.getByText('Not analysed yet.')).toBeInTheDocument()
    expect(screen.getByText('The raw data path is empty.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Analyse again' })).not.toBeInTheDocument()
  })

  it('test_result_drawer_null_data_path_and_duration_show_placeholders_and_run_code', async () => {
    // measurements.py: data_path null when the note cannot be inspected; duration_ms null when the
    // run never reached the plugin; error_code is a worker code (03 3.3).
    mockApi({
      'GET /api/measurements/result': json(
        result({
          data_path: null,
          last_run: {
            id: 'r2',
            plugin_id: 'raman_spectrum',
            origin: 'auto',
            started_at: '2026-12-06T10:12:00+09:00',
            duration_ms: null,
            outcome: 'failed',
            error_code: 'plugin_timeout',
            batch_id: null,
          },
        }),
      ),
    })
    renderWithProviders(
      <ResultDrawer row={measurementRow} onClose={() => undefined} analysis={analysis} analysisGate={null} />,
    )
    expect(await screen.findByText('No raw data path')).toBeInTheDocument()
    expect(screen.getByText('The analysis plugin ran out of time.')).toBeInTheDocument()
    expect(screen.getByText('—')).toBeInTheDocument()
    expect(screen.queryByText(/ ms$/)).not.toBeInTheDocument()
  })

  it('test_result_drawer_reanalyze_confirmation_sends_ticked_waivers', async () => {
    const user = userEvent.setup()
    const api = mockApi({
      'GET /api/measurements/result': json(result()),
      'POST /api/measurements/reanalyze': (request) =>
        (request.body as { waive: string[] }).waive.length === 0
          ? envelope(409, 'confirmation_required', { details: { conditions: ['overwrite'] } })
          : json({ job }, { status: 202 }),
    })
    const { client } = renderWithProviders(
      <ResultDrawer row={measurementRow} onClose={() => undefined} analysis={analysis} analysisGate={null} />,
    )
    seedShell(client)
    await user.click(await screen.findByRole('button', { name: 'Analyse again' }))
    const dialog = await screen.findByRole('dialog', { name: 'Confirm before analysing again' })
    const confirm = within(dialog).getByRole('button', { name: 'Analyse again' })
    expect(confirm).toBeDisabled()
    await user.click(within(dialog).getByRole('checkbox', { name: 'Results already exist.' }))
    await user.click(confirm)
    const calls = api.calls('POST /api/measurements/reanalyze')
    expect(calls.map((call) => call.body)).toEqual([
      { path: PATH, waive: [] },
      { path: PATH, waive: ['overwrite'] },
    ])
    expect(screen.queryByRole('dialog', { name: 'Confirm before analysing again' })).not.toBeInTheDocument()
  })

  it('test_result_drawer_reanalyze_needs_path_cannot_be_confirmed', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/measurements/result': json(result()),
      'POST /api/measurements/reanalyze': envelope(409, 'confirmation_required', {
        details: { conditions: ['needs_path', 'overwrite'] },
      }),
    })
    renderWithProviders(
      <ResultDrawer row={measurementRow} onClose={() => undefined} analysis={analysis} analysisGate={null} />,
    )
    await user.click(await screen.findByRole('button', { name: 'Analyse again' }))
    const dialog = await screen.findByRole('dialog', { name: 'Confirm before analysing again' })
    await user.click(within(dialog).getByRole('checkbox', { name: 'Results already exist.' }))
    expect(within(dialog).getByRole('button', { name: 'Analyse again' })).toBeDisabled()
    expect(within(dialog).getByText(/cannot be waived/)).toBeInTheDocument()
  })

  it('test_result_drawer_reanalyze_disabled_by_gate', async () => {
    mockApi({ 'GET /api/measurements/result': json(result()) })
    renderWithProviders(
      <ResultDrawer
        row={measurementRow}
        onClose={() => undefined}
        analysis={analysis}
        analysisGate="Raw data not mounted"
      />,
    )
    const button = await screen.findByRole('button', { name: 'Analyse again' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('title', 'Raw data not mounted')
  })

  it('test_result_drawer_other_rows_show_properties_and_body', async () => {
    const doc: NoteDoc = {
      path: '10_Samples/S-261006-01.md',
      name: 'S-261006-01',
      sha256: 'a'.repeat(64),
      mtime: '2026-12-06T10:00:00+09:00',
      size: 60,
      text: '---\ntype: sample\nmaterial: graphene\n---\n\n## Notes\nGrown on Cu.\n',
      // The server counts UTF-16 code units up to the end of the closing fence line.
      body_offset: 40,
      fm_state: 'ok',
      fm_error: null,
      type: 'sample',
      properties: [
        { key: 'type', type: 'text', value: 'sample', raw: 'sample', declared: false, issue: null },
        { key: 'material', type: 'text', value: 'graphene', raw: 'graphene', declared: true, issue: null },
      ],
      entity: null,
      path_class: 'entity_note',
      generated: null,
      read_only: null,
    }
    mockApi({ 'GET /api/notes/file': json(doc) })
    renderWithProviders(
      <ResultDrawer
        row={{ path: doc.path, name: doc.name, type: 'sample', values: { material: 'graphene' } }}
        onClose={() => undefined}
        analysis={analysis}
        analysisGate={null}
      />,
    )
    expect(await screen.findByText('graphene')).toBeInTheDocument()
    expect(screen.getByText(/Grown on Cu\./)).toBeInTheDocument()
  })
})
