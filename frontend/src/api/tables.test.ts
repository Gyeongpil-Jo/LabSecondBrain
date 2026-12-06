import { listPresets, listTableTypes, queryTable, runPreset } from '@/api/tables'
import { expectRoute, type RouteExpectation } from '@/test/api'

const QUERY = {
  type: 'sample',
  filters: [{ field: 'status', op: 'eq', value: 'done' }],
  sort: [{ field: 'name', direction: 'asc' }],
  limit: 5000,
} as const

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'list_table_types_calls_types', route: 'GET /api/tables/types', call: () => listTableTypes() },
  {
    name: 'query_table_posts_table_query',
    route: 'POST /api/tables/query',
    call: () => queryTable({ ...QUERY, filters: [...QUERY.filters], sort: [...QUERY.sort] }),
    body: QUERY,
  },
  { name: 'list_presets_calls_presets', route: 'GET /api/tables/presets', call: () => listPresets() },
  {
    name: 'run_preset_posts_params_to_encoded_id',
    route: 'POST /api/tables/presets/:id/run',
    call: () => runPreset('raman_by_sample', { note: 'S-1', min: 2 }),
    params: { id: 'raman_by_sample' },
    body: { params: { note: 'S-1', min: 2 } },
  },
]

describe('tables api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
