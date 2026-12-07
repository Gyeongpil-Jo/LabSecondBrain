import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { TableRow } from '@/api/types'
import { renderWithProviders } from '@/components/shell/testing'
import { NoteTable, PAGE_ROWS } from '@/components/tables/NoteTable'
import { initUi } from '@/lib/store'
import { UNCERTAIN, type ColumnFilterEntry, type ColumnSpec } from '@/lib/columns'

function spec(key: string, kind: ColumnSpec['kind'], overrides: Partial<ColumnSpec> = {}): ColumnSpec {
  return {
    key,
    type: kind === 'boolean' ? 'bool' : kind,
    kind,
    label: { ko: key, en: key },
    unit: null,
    enumOrder: null,
    statusColors: null,
    ...overrides,
  }
}

const specs: ColumnSpec[] = [
  spec('walltime_h', 'number', { unit: 'h' }),
  spec('rmsd_mean', 'number'),
  spec('status', 'enum', {
    enumOrder: ['raw', 'processed', 'discarded'],
    statusColors: { discarded: '1', processed: '4' },
  }),
  spec('input', 'link', { type: 'link' }),
]

function row(name: string, values: TableRow['values']): TableRow {
  return { path: `25_Sim_Runs/${name}.md`, name, type: 'sim_run', values }
}

const rows: TableRow[] = [
  row('SIM-261112-01', { walltime_h: 300, rmsd_mean: 0.42, status: 'processed', input: '[[INP-261110-01]]' }),
  row('SIM-261112-02', { walltime_h: 450, rmsd_mean: 0.61, status: 'discarded', input: '[[INP-261110-01]]' }),
  row('SIM-261112-03', { walltime_h: 800, rmsd_mean: 0.3, status: 'discarded', input: '[[INP-261110-02]]' }),
  row('SIM-261113-01', { walltime_h: 450, rmsd_mean: UNCERTAIN, status: 'raw', input: '[[INP-261110-02]]' }),
  row('SIM-261113-02', { walltime_h: 500, rmsd_mean: null, status: '', input: '' }),
]

function bodyNames(): string[] {
  const body = screen.getAllByRole('rowgroup')[1]
  if (body === undefined) throw new Error('no tbody')
  return within(body)
    .queryAllByRole('link')
    .map((link) => link.textContent ?? '')
    .filter((text) => text.startsWith('SIM-'))
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('NoteTable', () => {
  it('test_note_table_header_sort_keeps_blank_and_uncertain_rows_last', async () => {
    const user = userEvent.setup()
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    const header = screen.getByRole('button', { name: /^rmsd_mean/ })
    await user.click(header)
    expect(screen.getByRole('columnheader', { name: /rmsd_mean/ })).toHaveAttribute('aria-sort', 'ascending')
    expect(bodyNames()).toEqual(['SIM-261112-03', 'SIM-261112-01', 'SIM-261112-02', 'SIM-261113-01', 'SIM-261113-02'])
    await user.click(header)
    expect(bodyNames()).toEqual(['SIM-261112-02', 'SIM-261112-01', 'SIM-261112-03', 'SIM-261113-01', 'SIM-261113-02'])
    await user.click(header)
    expect(screen.getByRole('columnheader', { name: /rmsd_mean/ })).not.toHaveAttribute('aria-sort')
  })

  it('test_note_table_enum_sort_follows_declared_order', async () => {
    const user = userEvent.setup()
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    await user.click(screen.getByRole('button', { name: /^status/ }))
    expect(bodyNames()).toEqual(['SIM-261113-01', 'SIM-261112-01', 'SIM-261112-02', 'SIM-261112-03', 'SIM-261113-02'])
  })

  it('test_note_table_number_range_and_enum_filters_combine_with_and', () => {
    const filters: ColumnFilterEntry[] = [
      { id: 'walltime_h', value: { kind: 'number', range: [400, 600] } },
      { id: 'status', value: { kind: 'enum', anyOf: ['discarded', 'raw'] } },
    ]
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={filters} grouping={[]} />)
    expect(bodyNames()).toEqual(['SIM-261112-02', 'SIM-261113-01'])
    expect(screen.getByText('2 of 5 rows')).toBeInTheDocument()
  })

  it('test_note_table_grouping_shows_value_count_and_numeric_mean', () => {
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={['input']} />)
    const groupRows = screen.getAllByRole('row').filter((element) => element.dataset.grouped === 'true')
    expect(groupRows).toHaveLength(3)
    const first = groupRows[0]
    if (first === undefined) throw new Error('no group row')
    expect(first).toHaveTextContent('INP-261110-01')
    expect(first).toHaveTextContent('2 rows')
    expect(first).toHaveTextContent('mean 375')
    expect(groupRows[2]).toHaveTextContent('(blank)')
  })

  it('test_note_table_status_badge_color_uncertain_mark_and_unit_header', () => {
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    const discarded = screen.getAllByText('discarded')[0]
    expect(discarded).toHaveAttribute('data-testid', 'status-badge')
    expect(discarded).toHaveAttribute('data-color', '1')
    expect(screen.getByText('raw')).not.toHaveAttribute('data-color')
    expect(screen.getByLabelText('Needs checking')).toHaveTextContent(UNCERTAIN)
    expect(screen.getByRole('columnheader', { name: /^walltime_h\s*\(h\)$/ })).toBeInTheDocument()
  })

  it('test_note_table_row_click_opens_details_and_name_link_goes_to_workspace', async () => {
    const user = userEvent.setup()
    const onOpenRow = vi.fn()
    const { router } = renderWithProviders(
      <NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} onOpenRow={onOpenRow} />,
    )
    await user.click(screen.getByText('0.42'))
    expect(onOpenRow).toHaveBeenCalledWith(rows[0])
    await user.click(screen.getByRole('link', { name: 'SIM-261112-02' }))
    expect(onOpenRow).toHaveBeenCalledTimes(1)
    expect(router.state.location.pathname).toBe('/workspace')
    expect(new URLSearchParams(router.state.location.search).get('path')).toBe('25_Sim_Runs/SIM-261112-02.md')
  })

  it('test_note_table_draws_100_rows_and_show_more_adds_100', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 250 }, (_, index) =>
      row(`SIM-${String(index).padStart(3, '0')}`, {
        walltime_h: index,
        rmsd_mean: null,
        status: 'processed',
        input: '',
      }),
    )
    renderWithProviders(<NoteTable rows={many} specs={specs} filters={[]} grouping={[]} />)
    expect(bodyNames()).toHaveLength(PAGE_ROWS)
    await user.click(screen.getByRole('button', { name: 'Show 100 more' }))
    expect(bodyNames()).toHaveLength(2 * PAGE_ROWS)
    await user.click(screen.getByRole('button', { name: 'Show 100 more' }))
    expect(bodyNames()).toHaveLength(250)
    expect(screen.queryByRole('button', { name: 'Show 100 more' })).not.toBeInTheDocument()
  })
})
