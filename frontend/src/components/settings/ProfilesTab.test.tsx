import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { ProfileInfo, ProfileList, Status } from '@/api/types'
import { pluginFilesOf } from '@/components/settings/PluginTrustDialog'
import { ProfilesTab } from '@/components/settings/ProfilesTab'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

vi.mock('@/components/editor/CodeEditor', () => ({
  CodeEditor: ({ value }: { value: string }) => <pre data-testid="code-editor">{value}</pre>,
}))

function profile(overrides: Partial<ProfileInfo> = {}): ProfileInfo {
  return {
    id: 'evidence-lab',
    name: { ko: '증거 연구실', en: 'Evidence Lab' },
    description: null,
    source: 'builtin',
    valid: true,
    errors: [],
    cloned_from: null,
    active: true,
    editable: false,
    trust: 'not_required',
    ...overrides,
  }
}

const MY_LAB = profile({
  id: 'my-lab',
  name: { ko: '내 연구실', en: 'My Lab' },
  source: 'user',
  active: false,
  editable: true,
  trust: 'required',
  cloned_from: 'evidence-lab',
})

const LIST: ProfileList = { active: 'evidence-lab', items: [profile(), MY_LAB] }
const PLUGIN = { path: 'plugins/fit.py', size: 1234, sha256: 'f'.repeat(64) }
const CHANGED = { path: 'plugins/fit.py', size: 1300, sha256: 'e'.repeat(64) }

function renderTab(selected: string | null = null, onSelect = vi.fn()) {
  const client = createTestQueryClient()
  seedShell(client)
  const rendered = renderWithProviders(<ProfilesTab selected={selected} onSelect={onSelect} />, { client })
  return { ...rendered, onSelect }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('ProfilesTab', () => {
  it('test_profiles_cards_show_source_validity_trust_and_active', async () => {
    mockApi({
      'GET /api/profiles': json({
        active: 'evidence-lab',
        items: [
          profile(),
          { ...MY_LAB, valid: false, errors: [{ code: 'unknown_field', path: 'profile.yaml', message: 'x' }] },
        ],
      }),
    })
    renderTab()
    const mine = await screen.findByRole('listitem', { name: 'My Lab' })
    expect(within(mine).getByText('User')).toBeInTheDocument()
    expect(within(mine).getByText('Has errors')).toBeInTheDocument()
    expect(within(mine).getByText('unknown_field')).toBeInTheDocument()
    expect(within(mine).getByText('Plugins need confirmation')).toBeInTheDocument()
    expect(within(mine).getByRole('button', { name: 'Activate' })).toBeDisabled()
    const builtin = screen.getByRole('listitem', { name: 'Evidence Lab' })
    expect(within(builtin).getByText('Active')).toBeInTheDocument()
    expect(within(builtin).queryByRole('button', { name: 'Activate' })).toBeNull()
  })

  it('test_profile_activation_confirms_then_asks_plugin_trust_and_reactivates', async () => {
    const status: Status = statusFixture({ active_profile: 'my-lab', index: 'building' })
    let activations = 0
    const api = mockApi({
      'GET /api/profiles': json(LIST),
      'PUT /api/profiles/active': () => {
        activations += 1
        return activations === 1
          ? envelope(409, 'plugin_trust_required', { details: { files: [PLUGIN] } })
          : json({ active: 'my-lab', status })
      },
      'POST /api/profiles/:id/trust': json({
        profile_id: 'my-lab',
        trust: 'confirmed',
        confirmed_at: 'now',
        files: [PLUGIN],
      }),
    })
    const { client } = renderTab()
    const mine = await screen.findByRole('listitem', { name: 'My Lab' })
    await userEvent.click(within(mine).getByRole('button', { name: 'Activate' }))
    const confirm = screen.getByRole('dialog', { name: 'Activate My Lab?' })
    expect(within(confirm).getByText(/Notes in the vault are not moved/)).toBeInTheDocument()
    expect(api.calls('PUT /api/profiles/active')).toHaveLength(0)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Activate' }))

    const trust = await screen.findByRole('dialog', { name: 'Confirm the plugin files of My Lab' })
    expect(within(trust).getByText('plugins/fit.py')).toBeInTheDocument()
    expect(within(trust).getByText('1234 bytes')).toBeInTheDocument()
    expect(within(trust).getByText(PLUGIN.sha256)).toBeInTheDocument()
    await userEvent.click(within(trust).getByRole('button', { name: 'Trust and activate' }))

    await waitFor(() => expect(api.calls('PUT /api/profiles/active')).toHaveLength(2))
    expect(api.last('POST /api/profiles/:id/trust')?.body).toEqual({
      files: [{ path: PLUGIN.path, sha256: PLUGIN.sha256 }],
    })
    expect(api.last('PUT /api/profiles/active')?.body).toEqual({ profile_id: 'my-lab' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(client.getQueryData(keys.status())).toEqual(status)
  })

  it('test_plugin_files_changed_redraws_dialog_and_cancel_changes_nothing', async () => {
    const api = mockApi({
      'GET /api/profiles': json(LIST),
      'PUT /api/profiles/active': envelope(409, 'plugin_trust_required', { details: { files: [PLUGIN] } }),
      'POST /api/profiles/:id/trust': envelope(409, 'plugin_files_changed', { details: { files: [CHANGED] } }),
    })
    renderTab()
    const mine = await screen.findByRole('listitem', { name: 'My Lab' })
    await userEvent.click(within(mine).getByRole('button', { name: 'Activate' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Activate' }))
    const trust = await screen.findByRole('dialog', { name: 'Confirm the plugin files of My Lab' })
    await userEvent.click(within(trust).getByRole('button', { name: 'Trust and activate' }))
    expect(await within(trust).findByText(CHANGED.sha256)).toBeInTheDocument()
    expect(within(trust).getByText(/The plugin files changed/)).toBeInTheDocument()
    await userEvent.click(within(trust).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.calls('PUT /api/profiles/active')).toHaveLength(1)
  })

  it('test_profile_clone_sends_new_id_and_name_and_opens_files', async () => {
    const api = mockApi({
      'GET /api/profiles': json(LIST),
      'POST /api/profiles/:id/clone': json({ ...MY_LAB, id: 'lab-2' }, { status: 201 }),
    })
    const { onSelect } = renderTab()
    const builtin = await screen.findByRole('listitem', { name: 'Evidence Lab' })
    await userEvent.click(within(builtin).getByRole('button', { name: 'Clone' }))
    const dialog = screen.getByRole('dialog', { name: 'Clone Evidence Lab' })
    await userEvent.type(within(dialog).getByLabelText('New id'), 'lab-2')
    await userEvent.type(within(dialog).getByLabelText('Name (English)'), 'Lab 2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Clone' }))
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith('lab-2'))
    expect(api.last('POST /api/profiles/:id/clone')?.params.id).toBe('evidence-lab')
    expect(api.last('POST /api/profiles/:id/clone')?.body).toEqual({
      new_id: 'lab-2',
      name: { ko: 'Lab 2', en: 'Lab 2' },
    })
  })

  it('test_profile_clone_id_taken_stays_in_dialog', async () => {
    mockApi({
      'GET /api/profiles': json(LIST),
      'POST /api/profiles/:id/clone': envelope(409, 'profile_id_taken'),
    })
    renderTab()
    const builtin = await screen.findByRole('listitem', { name: 'Evidence Lab' })
    await userEvent.click(within(builtin).getByRole('button', { name: 'Clone' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('New id'), 'my-lab')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Clone' }))
    expect(await within(dialog).findByText('A profile with this id already exists.')).toBeInTheDocument()
  })

  it('test_builtin_profile_files_have_no_save_and_point_to_clone', async () => {
    mockApi({
      'GET /api/profiles': json(LIST),
      'GET /api/profiles/:id/files': json({
        items: [{ path: 'profile.yaml', size: 10, sha256: 'a'.repeat(64), editable: false }],
      }),
      'GET /api/profiles/:id/file': json({
        path: 'profile.yaml',
        text: 'id: evidence-lab\n',
        sha256: 'a'.repeat(64),
        editable: false,
      }),
    })
    renderTab('evidence-lab')
    expect(
      await screen.findByText('Built-in profiles cannot be changed. Clone the profile to edit it.'),
    ).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'profile.yaml' }))
    expect(await screen.findByTestId('code-editor')).toHaveTextContent('id: evidence-lab')
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'New template' })).toBeNull()
  })

  it('test_plugin_files_of_reads_details', () => {
    expect(pluginFilesOf({ files: [PLUGIN, { path: 3 }] })).toEqual([PLUGIN])
    expect(pluginFilesOf(null)).toEqual([])
  })
})
