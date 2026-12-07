import { screen, within } from '@testing-library/react'
import type { LineageSummary, NoteLinks } from '@/api/types'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { LinkPanel } from '@/components/workspace/LinkPanel'
import { json, mockApi } from '@/test/api'

const PATH = '18_Sim_Inputs/INP-261110-01.md'

const LINKS: NoteLinks = {
  backlinks: [
    {
      name: 'SIM-261112-01',
      path: '25_Sim_Runs/SIM-261112-01.md',
      title: 'SIM-261112-01',
      type: 'sim_run',
      field: 'input',
      kind: 'property',
      line: 3,
    },
    { name: 'Log', path: 'Daily/Log.md', title: 'Lab log', type: null, field: null, kind: 'body', line: 9 },
  ],
  outlinks: [
    {
      name: 'SYS-001',
      path: '17_Systems/SYS-001.md',
      field: 'system',
      kind: 'property',
      subpath: null,
      display: null,
      line: 2,
      ambiguous: false,
      target_type: 'system',
    },
    {
      name: 'Gone',
      path: null,
      field: null,
      kind: 'body',
      subpath: null,
      display: null,
      line: 8,
      ambiguous: false,
      target_type: null,
    },
    {
      name: 'Twin',
      path: null,
      field: null,
      kind: 'body',
      subpath: null,
      display: null,
      line: 9,
      ambiguous: true,
      target_type: null,
    },
  ],
  truncated: true,
}

const SUMMARY: LineageSummary = {
  type: 'sim_input',
  profile_id: 'computational-sim',
  in_active_profile: true,
  parents: [
    {
      field: 'system',
      parent_type: 'system',
      cardinality: 'one',
      required: true,
      items: [{ name: 'SYS-001', path: '17_Systems/SYS-001.md', type: 'system', status: 'in_use' }],
    },
  ],
  children: [
    {
      type: 'sim_run',
      field: 'input',
      total: 25,
      items: [{ name: 'SIM-261112-01', path: '25_Sim_Runs/SIM-261112-01.md', status: null }],
    },
  ],
  warnings: [{ code: 'missing_parent', field: 'protocol' }],
}

function setup() {
  const client = createTestQueryClient()
  seedShell(client)
  mockApi({
    'GET /api/notes/links': json(LINKS),
    'GET /api/notes/related-slides': json({ items: [] }),
    'GET /api/notes/lineage-summary': json(SUMMARY),
  })
  return renderWithProviders(<LinkPanel path={PATH} />, { client })
}

describe('LinkPanel', () => {
  it('test_backlinks_grouped_and_outlinks_marked_broken_or_ambiguous', async () => {
    setup()
    const backlinks = await screen.findByRole('region', { name: 'Backlinks (2)' })
    expect(within(backlinks).getByText('In property input')).toBeInTheDocument()
    expect(within(backlinks).getByRole('link', { name: 'Lab log' })).toBeInTheDocument()
    const outlinks = screen.getByRole('region', { name: 'Outgoing links (3)' })
    expect(within(outlinks).getByText('broken')).toBeInTheDocument()
    expect(within(outlinks).getByText('ambiguous')).toBeInTheDocument()
    expect(screen.getAllByText('Only the first 500 links are shown.')).toHaveLength(2)
  })

  it('test_lineage_summary_shows_parents_children_and_warning_codes', async () => {
    setup()
    const lineage = await screen.findByRole('region', { name: 'Lineage' })
    expect(await within(lineage).findByText('in_use')).toBeInTheDocument()
    expect(within(lineage).getByText('sim_run via input: 25')).toBeInTheDocument()
    expect(within(lineage).getByText('24 more')).toBeInTheDocument()
    expect(within(lineage).getByText('A required parent link is empty.')).toBeInTheDocument()
    expect(within(lineage).getByRole('link', { name: 'View in Lineage' })).toHaveAttribute(
      'href',
      `/lineage?root=${encodeURIComponent(PATH)}`,
    )
  })
})
