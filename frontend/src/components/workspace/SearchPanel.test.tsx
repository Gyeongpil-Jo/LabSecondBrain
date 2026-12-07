import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { SearchPanel } from '@/components/workspace/SearchPanel'
import { json, mockApi } from '@/test/api'

function setup(initialQuery = '', index: 'ready' | 'building' = 'ready') {
  const client = createTestQueryClient()
  seedShell(client, statusFixture({ index }))
  const api = mockApi({
    'GET /api/search': json({
      items: [
        {
          path: '50_Concepts/Radius of gyration.md',
          name: 'Radius of gyration',
          title: 'Radius of gyration',
          type: 'concept',
          snippet: 'the gyration <b>radius</b> of a protein',
          score: 1,
          generated_by: null,
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    }),
    'POST /api/tables/query': json({
      columns: [],
      rows: [{ path: '25_Sim_Runs/SIM-261112-01.md', name: 'SIM-261112-01', type: 'sim_run', values: {} }],
      total: 1,
      truncated: false,
    }),
  })
  const rendered = renderWithProviders(<SearchPanel initialQuery={initialQuery} />, { client })
  return { ...rendered, api }
}

describe('SearchPanel', () => {
  it('test_text_search_marks_snippet_without_parsing_html', async () => {
    const { api } = setup('gyration')
    const hit = await screen.findByTestId('search-hit')
    expect(within(hit).getByText('gyration', { selector: 'mark' })).toBeInTheDocument()
    expect(hit.querySelector('b')).toBeNull()
    expect(hit).toHaveTextContent('<b>radius</b>')
    expect(api.last('GET /api/search')?.query.get('q')).toBe('gyration')
    expect(api.last('GET /api/search')?.query.get('mode')).toBe('all')
  })

  it('test_property_search_sends_filters_as_table_query', async () => {
    const { api } = setup()
    fireEvent.click(screen.getByRole('radio', { name: 'Properties' }))
    fireEvent.change(screen.getByLabelText('Note type'), { target: { value: 'sim_run' } })
    fireEvent.change(screen.getByLabelText('Field'), { target: { value: 'rmsd_mean' } })
    fireEvent.change(screen.getByLabelText('Condition'), { target: { value: 'gt' } })
    fireEvent.change(screen.getByLabelText('Value'), { target: { value: '0.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByTestId('property-hit')
    expect(api.last('POST /api/tables/query')?.body).toEqual({
      type: 'sim_run',
      filters: [{ field: 'rmsd_mean', op: 'gt', value: 0.5 }],
      limit: 200,
    })
  })

  it('test_search_disabled_while_index_builds', async () => {
    const { api } = setup('gyration', 'building')
    expect(await screen.findByText('The search index is being built.')).toBeInTheDocument()
    await waitFor(() => expect(api.calls('GET /api/search')).toHaveLength(0))
  })
})
