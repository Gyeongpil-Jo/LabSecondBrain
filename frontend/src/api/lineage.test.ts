import { getLineageGraph, traceLineage } from '@/api/lineage'
import { expectRoute, type RouteExpectation } from '@/test/api'

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'get_lineage_graph_sends_filter_with_comma_lists',
    route: 'GET /api/lineage/graph',
    call: () =>
      getLineageGraph({
        types: ['system', 'sim_run'],
        statuses: ['done', 'raw'],
        q: 'S-',
        root: '17_Systems/SYS-001.md',
        direction: 'both',
        depth: 3,
        include_ppt: false,
      }),
    query: {
      types: 'system,sim_run',
      statuses: 'done,raw',
      q: 'S-',
      root: '17_Systems/SYS-001.md',
      direction: 'both',
      depth: '3',
      include_ppt: 'false',
    },
  },
  { name: 'get_lineage_graph_default_sends_nothing', route: 'GET /api/lineage/graph', call: () => getLineageGraph() },
  {
    name: 'trace_lineage_sends_path_direction_depth',
    route: 'GET /api/lineage/trace',
    call: () => traceLineage({ path: 'a.md', direction: 'ancestors', depth: 10 }),
    query: { path: 'a.md', direction: 'ancestors', depth: '10' },
  },
]

describe('lineage api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
