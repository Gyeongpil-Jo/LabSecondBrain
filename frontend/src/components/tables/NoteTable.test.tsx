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
  spec('L', 'number', { unit: 'nm' }),
  spec('IcRn', 'number'),
  spec('status', 'enum', { enumOrder: ['bonded', 'measured', 'dead'], statusColors: { dead: '1', measured: '4' } }),
  spec('stack', 'link', { type: 'link' }),
]

function row(name: string, values: TableRow['values']): TableRow {
  return { path: `30_Devices/${name}.md`, name, type: 'device', values }
}

const rows: TableRow[] = [
  row('G-JJ-001', { L: 300, IcRn: 0.42, status: 'measured', stack: '[[STK-A]]' }),
  row('G-JJ-002', { L: 450, IcRn: 0.61, status: 'dead', stack: '[[STK-A]]' }),
  row('G-JJ-003', { L: 800, IcRn: 0.3, status: 'dead', stack: '[[STK-B]]' }),
  row('G-SQ-001', { L: 450, IcRn: UNCERTAIN, status: 'bonded', stack: '[[STK-B]]' }),
  row('G-SQ-002', { L: 500, IcRn: null, status: '', stack: '' }),
]

function bodyNames(): string[] {
  const body = screen.getAllByRole('rowgroup')[1]
  if (body === undefined) throw new Error('no tbody')
  return within(body)
    .queryAllByRole('link')
    .map((link) => link.textContent ?? '')
    .filter((text) => text.startsWith('G-'))
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('NoteTable', () => {
  it('test_note_table_header_sort_keeps_blank_and_uncertain_rows_last', async () => {
    const user = userEvent.setup()
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    const header = screen.getByRole('button', { name: /^IcRn/ })
    await user.click(header)
    expect(screen.getByRole('columnheader', { name: /IcRn/ })).toHaveAttribute('aria-sort', 'ascending')
    expect(bodyNames()).toEqual(['G-JJ-003', 'G-JJ-001', 'G-JJ-002', 'G-SQ-001', 'G-SQ-002'])
    await user.click(header)
    expect(bodyNames()).toEqual(['G-JJ-002', 'G-JJ-001', 'G-JJ-003', 'G-SQ-001', 'G-SQ-002'])
    await user.click(header)
    expect(screen.getByRole('columnheader', { name: /IcRn/ })).not.toHaveAttribute('aria-sort')
  })

  it('test_note_table_enum_sort_follows_declared_order', async () => {
    const user = userEvent.setup()
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    await user.click(screen.getByRole('button', { name: /^status/ }))
    expect(bodyNames()).toEqual(['G-SQ-001', 'G-JJ-001', 'G-JJ-002', 'G-JJ-003', 'G-SQ-002'])
  })

  it('test_note_table_number_range_and_enum_filters_combine_with_and', () => {
    const filters: ColumnFilterEntry[] = [
      { id: 'L', value: { kind: 'number', range: [400, 600] } },
      { id: 'status', value: { kind: 'enum', anyOf: ['dead', 'bonded'] } },
    ]
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={filters} grouping={[]} />)
    expect(bodyNames()).toEqual(['G-JJ-002', 'G-SQ-001'])
    expect(screen.getByText('2 of 5 rows')).toBeInTheDocument()
  })

  it('test_note_table_grouping_shows_value_count_and_numeric_mean', () => {
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={['stack']} />)
    const groupRows = screen.getAllByRole('row').filter((element) => element.dataset.grouped === 'true')
    expect(groupRows).toHaveLength(3)
    const first = groupRows[0]
    if (first === undefined) throw new Error('no group row')
    expect(first).toHaveTextContent('STK-A')
    expect(first).toHaveTextContent('2 rows')
    expect(first).toHaveTextContent('mean 375')
    expect(groupRows[2]).toHaveTextContent('(blank)')
  })

  it('test_note_table_status_badge_color_uncertain_mark_and_unit_header', () => {
    renderWithProviders(<NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} />)
    const dead = screen.getAllByText('dead')[0]
    expect(dead).toHaveAttribute('data-testid', 'status-badge')
    expect(dead).toHaveAttribute('data-color', '1')
    expect(screen.getByText('bonded')).not.toHaveAttribute('data-color')
    expect(screen.getByLabelText('Needs checking')).toHaveTextContent(UNCERTAIN)
    expect(screen.getByRole('columnheader', { name: /^L\s*\(nm\)$/ })).toBeInTheDocument()
  })

  it('test_note_table_row_click_opens_details_and_name_link_goes_to_workspace', async () => {
    const user = userEvent.setup()
    const onOpenRow = vi.fn()
    const { router } = renderWithProviders(
      <NoteTable rows={rows} specs={specs} filters={[]} grouping={[]} onOpenRow={onOpenRow} />,
    )
    await user.click(screen.getByText('0.42'))
    expect(onOpenRow).toHaveBeenCalledWith(rows[0])
    await user.click(screen.getByRole('link', { name: 'G-JJ-002' }))
    expect(onOpenRow).toHaveBeenCalledTimes(1)
    expect(router.state.location.pathname).toBe('/workspace')
    expect(new URLSearchParams(router.state.location.search).get('path')).toBe('30_Devices/G-JJ-002.md')
  })

  it('test_note_table_draws_100_rows_and_show_more_adds_100', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 250 }, (_, index) =>
      row(`G-${String(index).padStart(3, '0')}`, { L: index, IcRn: null, status: 'measured', stack: '' }),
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
