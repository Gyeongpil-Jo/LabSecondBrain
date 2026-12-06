import {
  getMeasurementResult,
  listPendingMeasurements,
  reanalyzeMeasurement,
  runMeasurements,
} from '@/api/measurements'
import { expectRoute, type RouteExpectation } from '@/test/api'

const PATH = '20_Measurements/Raman/Raman-261007-01.md'

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'list_pending_measurements_sends_page',
    route: 'GET /api/measurements/pending',
    call: () => listPendingMeasurements({ limit: 10, offset: 20 }),
    query: { limit: '10', offset: '20' },
  },
  {
    name: 'run_measurements_posts_paths',
    route: 'POST /api/measurements/run',
    call: () => runMeasurements([PATH]),
    body: { paths: [PATH] },
  },
  {
    name: 'reanalyze_measurement_defaults_to_empty_waive',
    route: 'POST /api/measurements/reanalyze',
    call: () => reanalyzeMeasurement(PATH),
    body: { path: PATH, waive: [] },
  },
  {
    name: 'reanalyze_measurement_sends_confirmed_waivers',
    route: 'POST /api/measurements/reanalyze',
    call: () => reanalyzeMeasurement(PATH, ['overwrite', 'missing_conditions']),
    body: { path: PATH, waive: ['overwrite', 'missing_conditions'] },
  },
  {
    name: 'get_measurement_result_sends_path',
    route: 'GET /api/measurements/result',
    call: () => getMeasurementResult(PATH),
    query: { path: PATH },
  },
]

describe('measurements api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
