import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { BatchCommitResult, BatchPreview, ProfileDetail, TemplatesInfo } from '@/api/types'
import { BatchImportModal, entityFieldKeys, formatForFile } from '@/components/capture/BatchImportModal'
import { capabilitiesFixture, createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { statusFixture } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

const TEMPLATES: TemplatesInfo = {
  profile_id: 'computational-sim',
  entities: [
    {
      type: 'sim_run',
      label: { ko: '시뮬레이션 런', en: 'Simulation run' },
      template: 'sim_run.knap.md',
      quick_capture: true,
      name_input: false,
    },
    {
      type: 'project',
      label: { ko: '프로젝트', en: 'Project' },
      template: 'p.knap.md',
      quick_capture: true,
      name_input: true,
    },
  ],
  quick_actions: [],
}

const PROFILE = {
  id: 'computational-sim',
  profile: { entities: { sim_run: { fields: [{ key: 'host' }, { key: 'kind' }] } } },
} as unknown as ProfileDetail

function preview(overrides: Partial<BatchPreview> = {}): BatchPreview {
  return {
    job_id: 'imp-1',
    entity: 'sim_run',
    total: 3,
    ok: 2,
    errors: 1,
    conflicts: 0,
    ignored_columns: ['Host Name'],
    expires_at: '2026-12-06T10:45:00+09:00',
    rows: [
      {
        row: 1,
        status: 'ok',
        name: 'SIM-261112-01',
        path: '25_Sim_Runs/SIM-261112-01.md',
        filled_keys: ['host'],
        warnings: [],
        errors: [],
      },
      {
        row: 2,
        status: 'ok',
        name: 'SIM-261112-02',
        path: '25_Sim_Runs/SIM-261112-02.md',
        filled_keys: [],
        warnings: [],
        errors: [],
      },
      {
        row: 3,
        status: 'error',
        name: null,
        path: null,
        filled_keys: [],
        warnings: [],
        errors: [{ code: 'bad_date', field: 'date', message: 'x' }],
      },
    ],
    ...overrides,
  }
}

function renderModal(limit = 5_242_880) {
  const client = createTestQueryClient()
  const capabilities = capabilitiesFixture()
  seedShell(client, statusFixture(), { ...capabilities, limits: { ...capabilities.limits, batch_max_bytes: limit } })
  return renderWithProviders(<BatchImportModal onClose={() => {}} />, { client })
}

async function chooseCsv(content = 'name,Host Name\nSIM-261112-01,cluster-a\n'): Promise<File> {
  const file = new File([content], 'runs.csv', { type: 'text/csv' })
  await userEvent.upload(screen.getByLabelText('File (.csv, .json, .bib)'), file)
  return file
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('BatchImportModal', () => {
  it('test_batch_import_preview_shows_rows_and_needs_skip_for_error_rows', async () => {
    const result: BatchCommitResult = {
      batch_id: 'batch-7',
      created: ['25_Sim_Runs/SIM-261112-01.md', '25_Sim_Runs/SIM-261112-02.md'],
      skipped: [{ row: 3, code: 'bad_date' }],
    }
    const api = mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(preview()),
      'POST /api/templates/batch': json(result),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('3 rows: 2 ready, 1 with errors, 0 conflicts')).toBeInTheDocument()
    const sent = api.last('POST /api/templates/batch/preview')?.body as FormData
    expect(sent.get('entity')).toBe('sim_run')
    expect(sent.get('format')).toBe('csv')
    expect((sent.get('file') as File).name).toBe('runs.csv')

    // Error rows need "skip rows with problems".
    const run = screen.getByRole('button', { name: 'Import 2 notes' })
    expect(run).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Skip rows with problems' }))
    expect(run).toBeEnabled()

    // Status filter.
    await userEvent.selectOptions(screen.getByLabelText('Show rows'), 'error')
    const table = screen.getByRole('table')
    expect(within(table).getAllByRole('row')).toHaveLength(2)

    await userEvent.click(run)
    expect(await screen.findByText('2 notes created.')).toBeInTheDocument()
    expect(api.last('POST /api/templates/batch')?.body).toEqual({ job_id: 'imp-1', skip_invalid: true })
    await userEvent.click(screen.getByRole('button', { name: 'Rollback preview' }))
    expect(getUi().modal).toEqual({ kind: 'rollbackPreview', batchId: 'batch-7' })
  })

  it('test_batch_import_row_codes_and_warnings_use_capture_messages', async () => {
    mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(
        preview({
          rows: [
            {
              row: 1,
              status: 'ok',
              name: 'SIM-261112-01',
              path: '25_Sim_Runs/SIM-261112-01.md',
              filled_keys: [],
              warnings: ['4:2 INVALID_FILTER_INPUT: Could not parse "x" as a date', 'raw_path file not found'],
              errors: [],
            },
            {
              row: 2,
              status: 'conflict',
              name: 'SIM-261112-01',
              path: null,
              filled_keys: [],
              warnings: [],
              errors: [{ code: 'duplicate_in_upload', field: null, message: 'x' }],
            },
            {
              row: 3,
              status: 'error',
              name: null,
              path: null,
              filled_keys: [],
              warnings: [],
              errors: [
                { code: 'bad_number', field: 'thickness', message: 'x' },
                { code: 'brand_new_code', field: null, message: 'x' },
              ],
            },
          ],
        }),
      ),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const table = await screen.findByRole('table')
    const warning = within(table).getByText(
      'Line 4, column 2: A template filter could not read a value and kept it as entered.',
    )
    expect(warning).toHaveAttribute('title', '4:2 INVALID_FILTER_INPUT: Could not parse "x" as a date')
    expect(within(table).getByText('raw_path file not found')).toBeInTheDocument()
    expect(within(table).getByText('Another row of this file gives the same note name.')).toBeInTheDocument()
    expect(within(table).getByText('Not a number.')).toBeInTheDocument()
    expect(within(table).getByText('brand_new_code')).toBeInTheDocument()
  })

  it('test_batch_import_column_map_reruns_preview', async () => {
    const api = mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(preview({ errors: 0, rows: [] })),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const column = await screen.findByText('Host Name')
    const select = within(column.closest('label') as HTMLElement).getByRole('combobox')
    await waitFor(() => expect(within(select).getByRole('option', { name: 'host' })).toBeInTheDocument())
    await userEvent.selectOptions(select, 'host')
    await userEvent.click(screen.getByRole('button', { name: 'Preview again with these columns' }))
    await waitFor(() => expect(api.calls('POST /api/templates/batch/preview')).toHaveLength(2))
    const body = api.last('POST /api/templates/batch/preview')?.body as FormData
    expect(JSON.parse(body.get('column_map') as string)).toEqual({ 'Host Name': 'host' })
  })

  it('test_batch_import_file_over_limit_is_not_sent', async () => {
    const api = mockApi({ 'GET /api/templates': json(TEMPLATES) })
    renderModal(10)
    await chooseCsv('name\nSIM-261112-01\nSIM-261112-02\n')
    expect(screen.getByText(/the limit is 10 bytes/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled()
    expect(api.calls('POST /api/templates/batch/preview')).toHaveLength(0)
  })

  it('test_batch_import_entity_not_importable_shown_next_to_entity', async () => {
    mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': envelope(422, 'entity_not_importable'),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Project (project)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'project')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const message = await screen.findByText('This note type cannot be imported in bulk.')
    expect(screen.getByLabelText('Note type')).toHaveAttribute('aria-describedby', message.id)
  })

  it('test_batch_import_bibtex_takes_no_entity', async () => {
    const api = mockApi({
      'GET /api/templates': json(TEMPLATES),
      'POST /api/templates/batch/preview': json(
        preview({ entity: 'literature_import', ignored_columns: [], rows: [] }),
      ),
    })
    renderModal()
    const file = new File(['@article{a, title={x}}'], 'refs.bib')
    await userEvent.upload(screen.getByLabelText('File (.csv, .json, .bib)'), file)
    expect(screen.getByLabelText('Format')).toHaveValue('bibtex')
    expect(screen.getByLabelText('Note type')).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(api.calls('POST /api/templates/batch/preview')).toHaveLength(1))
    const body = api.last('POST /api/templates/batch/preview')?.body as FormData
    expect(body.get('entity')).toBeNull()
    expect(body.get('format')).toBe('bibtex')
  })

  it('test_batch_import_partial_commit_lists_created_notes_and_offers_rollback', async () => {
    const api = mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(preview({ errors: 0, total: 2 })),
      'POST /api/templates/batch': envelope(409, 'batch_partially_committed', {
        message: 'the import stopped after 1 notes; roll back batch batch-9',
        details: { batch_id: 'batch-9', created: ['25_Sim_Runs/SIM-261112-01.md'], cause: 'index_not_ready' },
      }),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Import 2 notes' }))

    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('The import stopped after 1 notes were created.')).toBeInTheDocument()
    expect(within(alert).getByText('Reason: The search index is still being built.')).toBeInTheDocument()
    expect(within(alert).getByRole('listitem')).toHaveTextContent('25_Sim_Runs/SIM-261112-01.md')
    expect(alert).not.toHaveTextContent('roll back batch batch-9')
    // The preview is used up: no second import of the same preview.
    expect(screen.queryByRole('button', { name: 'Import 2 notes' })).not.toBeInTheDocument()

    await userEvent.click(within(alert).getByRole('button', { name: 'Preview the file again' }))
    await waitFor(() => expect(api.calls('POST /api/templates/batch/preview')).toHaveLength(2))
    expect(await screen.findByRole('button', { name: 'Import 2 notes' })).toBeInTheDocument()
  })

  it('test_batch_import_partial_commit_rollback_opens_preview_of_that_batch', async () => {
    mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(preview({ errors: 0, total: 2 })),
      'POST /api/templates/batch': envelope(409, 'batch_partially_committed', {
        details: { batch_id: 'batch-9', created: ['25_Sim_Runs/SIM-261112-01.md'], cause: 'brand_new_cause' },
      }),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Import 2 notes' }))
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('Reason: Unexpected error (brand_new_cause).')).toBeInTheDocument()
    await userEvent.click(within(alert).getByRole('button', { name: 'Rollback preview' }))
    expect(getUi().modal).toEqual({ kind: 'rollbackPreview', batchId: 'batch-9' })
  })

  it('test_batch_import_second_commit_of_used_preview_offers_start_again', async () => {
    const api = mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': json(preview({ errors: 0, total: 2 })),
      'POST /api/templates/batch': envelope(404, 'import_expired', { message: 'the preview has expired' }),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Import 2 notes' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('This preview was already used or has expired.')
    expect(screen.queryByRole('button', { name: 'Import 2 notes' })).not.toBeInTheDocument()
    await userEvent.click(within(alert).getByRole('button', { name: 'Preview the file again' }))
    await waitFor(() => expect(api.calls('POST /api/templates/batch/preview')).toHaveLength(2))
    expect(await screen.findByRole('button', { name: 'Import 2 notes' })).toBeInTheDocument()
    expect(screen.queryByText(/already used or has expired/)).not.toBeInTheDocument()
  })

  it.each([
    [{ limit_columns: 1000, columns: 1204 }, 'The file has 1204 columns; at most 1000 can be imported.'],
    [{ limit_rows: 2000, rows: 2500 }, 'The file has 2500 rows; at most 2000 can be imported at once.'],
    [{ limit_bytes: 5_242_880, bytes: 6_000_000 }, 'The file is 6000000 bytes; the limit is 5242880 bytes.'],
    [null, 'The file is over a size limit.'],
  ])('test_batch_import_size_limit_details_read_as_plain_text_%#', async (details, text) => {
    mockApi({
      'GET /api/templates': json(TEMPLATES),
      'GET /api/profiles/:id': json(PROFILE),
      'POST /api/templates/batch/preview': envelope(413, 'size_limit', { details }),
    })
    renderModal()
    await screen.findByRole('option', { name: 'Simulation run (sim_run)' })
    await chooseCsv()
    await userEvent.selectOptions(screen.getByLabelText('Note type'), 'sim_run')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })

  it('test_batch_helpers_pick_format_and_field_keys', () => {
    expect(formatForFile('a.BIB')).toBe('bibtex')
    expect(formatForFile('a.json')).toBe('json')
    expect(formatForFile('a.csv')).toBe('csv')
    expect(entityFieldKeys(PROFILE.profile, 'sim_run')).toEqual(['host', 'kind'])
    expect(entityFieldKeys(PROFILE.profile, 'missing')).toEqual([])
    expect(entityFieldKeys(null, 'sim_run')).toEqual([])
  })
})
