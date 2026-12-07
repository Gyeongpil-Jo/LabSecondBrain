import {
  getCapabilities,
  getHealth,
  getJob,
  getSettings,
  getStatus,
  getVaultAdoption,
  listJobs,
  postVaultAdoption,
} from '@/api/system'
import { expectRoute, type RouteExpectation } from '@/test/api'

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_health_calls_health', route: 'GET /api/health', call: () => getHealth() },
  { name: 'get_status_calls_status', route: 'GET /api/status', call: () => getStatus() },
  { name: 'get_capabilities_calls_capabilities', route: 'GET /api/capabilities', call: () => getCapabilities() },
  { name: 'get_settings_calls_settings', route: 'GET /api/settings', call: () => getSettings() },
  { name: 'get_vault_adoption_calls_adoption', route: 'GET /api/vault/adoption', call: () => getVaultAdoption() },
  {
    name: 'post_vault_adoption_sends_profile_id',
    route: 'POST /api/vault/adoption',
    call: () => postVaultAdoption('computational-sim'),
    body: { profile_id: 'computational-sim' },
  },
  {
    name: 'list_jobs_sends_state_and_kind',
    route: 'GET /api/jobs',
    call: () => listJobs({ state: 'running', kind: 'analyze' }),
    query: { state: 'running', kind: 'analyze' },
  },
  {
    name: 'get_job_encodes_id_segment',
    route: 'GET /api/jobs/:id',
    call: () => getJob('20261206T101200-3fa9c1'),
    params: { id: '20261206T101200-3fa9c1' },
  },
]

describe('system api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
