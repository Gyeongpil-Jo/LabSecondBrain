import { screen, within } from '@testing-library/react'
import type { LineageSummary, NoteLinks } from '@/api/types'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { LinkPanel } from '@/components/workspace/LinkPanel'
import { json, mockApi } from '@/test/api'

const PATH = 'Devices/G-JJ-003.md'

const LINKS: NoteLinks = {
  backlinks: [
    {
      name: 'M-1',
      path: 'Measurements/M-1.md',
      title: 'M-1',
      type: 'measurement',
      field: 'device',
      kind: 'property',
      line: 3,
    },
    { name: 'Log', path: 'Daily/Log.md', title: 'Lab log', type: null, field: null, kind: 'body', line: 9 },
  ],
  outlinks: [
    {
      name: 'S-1',
      path: 'Samples/S-1.md',
      field: 'sample',
      kind: 'property',
      subpath: null,
      display: null,
      line: 2,
      ambiguous: false,
      target_type: 'sample',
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
  type: 'device',
  profile_id: 'device-lineage-eln',
  in_active_profile: true,
  parents: [
    {
      field: 'sample',
      parent_type: 'sample',
      cardinality: 'one',
      required: true,
      items: [{ name: 'S-1', path: 'Samples/S-1.md', type: 'sample', status: 'grown' }],
    },
  ],
  children: [
    {
      type: 'measurement',
      field: 'device',
      total: 25,
      items: [{ name: 'M-1', path: 'Measurements/M-1.md', status: null }],
    },
  ],
  warnings: [{ code: 'missing_parent', field: 'board' }],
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
    expect(within(backlinks).getByText('In property device')).toBeInTheDocument()
    expect(within(backlinks).getByRole('link', { name: 'Lab log' })).toBeInTheDocument()
    const outlinks = screen.getByRole('region', { name: 'Outgoing links (3)' })
    expect(within(outlinks).getByText('broken')).toBeInTheDocument()
    expect(within(outlinks).getByText('ambiguous')).toBeInTheDocument()
    expect(screen.getAllByText('Only the first 500 links are shown.')).toHaveLength(2)
  })

  it('test_lineage_summary_shows_parents_children_and_warning_codes', async () => {
    setup()
    const lineage = await screen.findByRole('region', { name: 'Lineage' })
    expect(await within(lineage).findByText('grown')).toBeInTheDocument()
    expect(within(lineage).getByText('measurement via device: 25')).toBeInTheDocument()
    expect(within(lineage).getByText('24 more')).toBeInTheDocument()
    expect(within(lineage).getByText('A required parent link is empty.')).toBeInTheDocument()
    expect(within(lineage).getByRole('link', { name: 'View in Lineage' })).toHaveAttribute(
      'href',
      `/lineage?root=${encodeURIComponent(PATH)}`,
    )
  })
})
