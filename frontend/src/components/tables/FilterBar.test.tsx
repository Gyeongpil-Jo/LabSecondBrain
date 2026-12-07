import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import type { TableRow } from '@/api/types'
import { FilterBar } from '@/components/tables/FilterBar'
import type { ColumnFilterEntry, ColumnSpec } from '@/lib/columns'
import { initUi } from '@/lib/store'

function spec(key: string, kind: ColumnSpec['kind'], overrides: Partial<ColumnSpec> = {}): ColumnSpec {
  return {
    key,
    type: kind,
    kind,
    label: { ko: key, en: key },
    unit: null,
    enumOrder: null,
    statusColors: null,
    ...overrides,
  }
}

const specs = [
  spec('walltime_h', 'number'),
  spec('status', 'enum', { enumOrder: ['processed', 'discarded'] }),
  spec('rmsd_mean', 'number'),
]
const rows: TableRow[] = [
  { path: 'a.md', name: 'a', type: 'sim_run', values: { walltime_h: 1, status: 'discarded' } },
  { path: 'b.md', name: 'b', type: 'sim_run', values: { walltime_h: 2, status: 'raw' } },
]

type State = { filters: ColumnFilterEntry[]; visible: string[]; grouping: string[] }

function Harness({ onState }: { onState: (state: State) => void }) {
  const [filters, setFilters] = useState<ColumnFilterEntry[]>([])
  const [visible, setVisible] = useState<string[]>(['walltime_h', 'status', 'rmsd_mean'])
  const [grouping, setGrouping] = useState<string[]>([])
  onState({ filters, visible, grouping })
  return (
    <FilterBar
      specs={specs}
      visible={visible}
      onVisibleChange={setVisible}
      filters={filters}
      onFiltersChange={setFilters}
      grouping={grouping}
      onGroupingChange={setGrouping}
      rows={rows}
    />
  )
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('FilterBar', () => {
  it('test_filter_bar_builds_number_range_and_enum_any_of', async () => {
    const user = userEvent.setup()
    let state: State = { filters: [], visible: [], grouping: [] }
    render(<Harness onState={(next) => (state = next)} />)

    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'walltime_h')
    await user.type(screen.getByRole('spinbutton', { name: 'Minimum of walltime_h' }), '400')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'status')
    // Declared values first, then the other values seen in the rows.
    const options = screen
      .getAllByRole('checkbox')
      .filter((box) => box.closest('[role="group"][aria-label="Values of status"]'))
    expect(options.map((box) => box.parentElement?.textContent)).toEqual(['processed', 'discarded', 'raw'])
    await user.click(screen.getByRole('checkbox', { name: 'discarded' }))

    expect(state.filters).toEqual([
      { id: 'walltime_h', value: { kind: 'number', range: [400, null] } },
      { id: 'status', value: { kind: 'enum', anyOf: ['discarded'] } },
    ])
  })

  it('test_filter_bar_blank_modes_and_remove', async () => {
    const user = userEvent.setup()
    let state: State = { filters: [], visible: [], grouping: [] }
    render(<Harness onState={(next) => (state = next)} />)
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'rmsd_mean')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter mode for rmsd_mean' }), 'blankOnly')
    expect(state.filters).toEqual([{ id: 'rmsd_mean', value: { kind: 'blank', only: true } }])
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter mode for rmsd_mean' }), 'notBlank')
    expect(state.filters).toEqual([{ id: 'rmsd_mean', value: { kind: 'blank', only: false } }])
    await user.click(screen.getByRole('button', { name: 'Remove filter on rmsd_mean' }))
    expect(state.filters).toEqual([])
  })

  it('test_filter_bar_hiding_column_drops_its_filter_and_grouping', async () => {
    const user = userEvent.setup()
    let state: State = { filters: [], visible: [], grouping: [] }
    render(<Harness onState={(next) => (state = next)} />)
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add filter…' }), 'status')
    await user.click(screen.getByText(/^Group by/))
    await user.click(screen.getAllByRole('checkbox', { name: 'status' }).at(-1) as HTMLElement)
    expect(state.grouping).toEqual(['status'])
    await user.click(screen.getByText(/^Columns/))
    await user.click(screen.getAllByRole('checkbox', { name: 'status' })[0] as HTMLElement)
    expect(state.visible).toEqual(['walltime_h', 'rmsd_mean'])
    expect(state.filters).toEqual([])
    expect(state.grouping).toEqual([])
  })
})
