import {
  cloneProfile,
  getPluginTrust,
  getProfile,
  getProfileFile,
  listProfileFiles,
  listProfiles,
  reloadProfiles,
  saveProfileFile,
  setActiveProfile,
  trustPlugins,
  validateProfile,
} from '@/api/profiles'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)
const ID = 'my-lab'

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'list_profiles_calls_profiles', route: 'GET /api/profiles', call: () => listProfiles() },
  {
    name: 'get_profile_uses_id_segment',
    route: 'GET /api/profiles/:id',
    call: () => getProfile(ID),
    params: { id: ID },
  },
  {
    name: 'set_active_profile_puts_profile_id',
    route: 'PUT /api/profiles/active',
    call: () => setActiveProfile(ID),
    body: { profile_id: ID },
  },
  {
    name: 'clone_profile_posts_new_id_and_name',
    route: 'POST /api/profiles/:id/clone',
    call: () => cloneProfile('computational-sim', { new_id: ID, name: { ko: '내 시뮬레이션', en: 'My sim' } }),
    params: { id: 'computational-sim' },
    body: { new_id: ID, name: { ko: '내 시뮬레이션', en: 'My sim' } },
  },
  { name: 'list_profile_files_calls_files', route: 'GET /api/profiles/:id/files', call: () => listProfileFiles(ID) },
  {
    name: 'get_profile_file_sends_path',
    route: 'GET /api/profiles/:id/file',
    call: () => getProfileFile(ID, 'templates/system.knap.md'),
    query: { path: 'templates/system.knap.md' },
  },
  {
    name: 'save_profile_file_existing_sends_if_match',
    route: 'PUT /api/profiles/:id/file',
    call: () => saveProfileFile(ID, 'profile.yaml', 'id: my-lab\n', SHA),
    query: { path: 'profile.yaml' },
    body: { text: 'id: my-lab\n' },
    ifMatch: SHA,
  },
  {
    name: 'save_profile_file_new_template_sends_no_if_match',
    route: 'PUT /api/profiles/:id/file',
    call: () => saveProfileFile(ID, 'templates/new.knap.md', '---\n'),
    query: { path: 'templates/new.knap.md' },
    body: { text: '---\n' },
  },
  {
    name: 'validate_profile_sends_draft_files',
    route: 'POST /api/profiles/:id/validate',
    call: () => validateProfile(ID, { 'profile.yaml': 'x' }),
    body: { files: { 'profile.yaml': 'x' } },
  },
  {
    name: 'validate_profile_without_drafts_sends_empty_object',
    route: 'POST /api/profiles/:id/validate',
    call: () => validateProfile(ID),
    body: {},
  },
  { name: 'get_plugin_trust_calls_plugins', route: 'GET /api/profiles/:id/plugins', call: () => getPluginTrust(ID) },
  {
    name: 'trust_plugins_sends_paths_and_hashes_shown',
    route: 'POST /api/profiles/:id/trust',
    call: () => trustPlugins(ID, [{ path: 'plugins/trajectory_summary.py', size: 120, sha256: SHA }]),
    body: { files: [{ path: 'plugins/trajectory_summary.py', sha256: SHA }] },
  },
  { name: 'reload_profiles_posts_without_body', route: 'POST /api/profiles/reload', call: () => reloadProfiles() },
]

describe('profiles api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
