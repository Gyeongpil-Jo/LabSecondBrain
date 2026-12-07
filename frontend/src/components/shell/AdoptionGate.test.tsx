import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { ProfileInfo, VaultAdoption } from '@/api/types'
import { AdoptionGate, unsafeConfigKeysOf } from '@/components/shell/AdoptionGate'
import { createTestQueryClient, renderWithProviders, statusFixture } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

function profile(id: string, overrides: Partial<ProfileInfo> = {}): ProfileInfo {
  return {
    id,
    name: { ko: `${id} 한국어`, en: `${id} English` },
    description: null,
    source: 'builtin',
    valid: true,
    errors: [],
    cloned_from: null,
    active: false,
    editable: false,
    trust: 'not_required',
    ...overrides,
  }
}

function adoption(dirty: string[] = []): VaultAdoption {
  return {
    preview: {
      md_count: 42,
      canvas_count: 1,
      git_layout: 'directory',
      git_branch: 'main',
      dirty_count: dirty.length,
      dirty_paths: dirty,
      adoptable: dirty.length === 0,
      has_obsidian: true,
      initial_commit_files: null,
      initial_commit_bytes: null,
      largest_files: [],
      nfd_names: 0,
      symlinks: 0,
      frontmatter_errors: 0,
    },
    profiles: [profile('computational-sim'), profile('broken', { valid: false, source: 'user' })],
  }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('AdoptionGate', () => {
  it('test_adoption_gate_dirty_worktree_lists_paths_and_disables_confirm', async () => {
    mockApi({ 'GET /api/vault/adoption': json(adoption(['notes/a.md', '25_Sim_Runs/b.md'])) })
    renderWithProviders(<AdoptionGate />)
    const list = await screen.findByRole('list', { name: 'The Git working tree has uncommitted changes' })
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['notes/a.md', '25_Sim_Runs/b.md'])
    expect(screen.getByText('Commit or revert these changes first, then try again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Use as vault' })).toBeDisabled()
  })

  it('test_adoption_gate_409_dirty_worktree_redraws_paths_from_details', async () => {
    const api = mockApi({
      'GET /api/vault/adoption': json(adoption()),
      'POST /api/vault/adoption': envelope(409, 'adoption_dirty_worktree', { details: { paths: ['late.md'] } }),
    })
    renderWithProviders(<AdoptionGate />)
    const confirm = await screen.findByRole('button', { name: 'Use as vault' })
    expect(confirm).toBeEnabled()
    await userEvent.click(confirm)
    const list = await screen.findByRole('list', { name: 'The Git working tree has uncommitted changes' })
    expect(within(list).getByText('late.md')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Use as vault' })).toBeDisabled()
    expect(api.last('POST /api/vault/adoption')?.body).toEqual({ profile_id: 'computational-sim' })
  })

  it('test_adoption_gate_confirm_stores_returned_status', async () => {
    const adopted = statusFixture({ index: 'building' })
    mockApi({
      'GET /api/vault/adoption': json(adoption()),
      'POST /api/vault/adoption': json(adopted),
      'GET /api/status': json(adopted),
    })
    const client = createTestQueryClient()
    renderWithProviders(<AdoptionGate />, { client })
    expect(await screen.findByText('computational-sim English')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /broken/ })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Use as vault' }))
    await waitFor(() => expect(client.getQueryData(keys.status())).toEqual(adopted))
  })

  it('test_adoption_gate_get_409_unsafe_git_config_lists_keys_and_offers_retry', async () => {
    const api = mockApi({
      'GET /api/vault/adoption': envelope(409, 'adoption_unsafe_git_config', {
        details: { keys: ['filter.lfs.process', 'core.pager'] },
      }),
    })
    renderWithProviders(<AdoptionGate />)
    const list = await screen.findByRole('list', { name: 'The Git repository has settings that can run commands' })
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['filter.lfs.process', 'core.pager'])
    expect(screen.getByText(/git config --unset/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Use as vault' })).not.toBeInTheDocument()
    api.set({ 'GET /api/vault/adoption': json(adoption()) })
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: 'Use as vault' })).toBeEnabled()
  })

  it('test_adoption_gate_post_409_unsafe_git_config_shows_keys_and_disables_confirm', async () => {
    mockApi({
      'GET /api/vault/adoption': json(adoption()),
      'POST /api/vault/adoption': envelope(409, 'adoption_unsafe_git_config', {
        details: { keys: ['include.path'] },
      }),
    })
    renderWithProviders(<AdoptionGate />)
    await userEvent.click(await screen.findByRole('button', { name: 'Use as vault' }))
    const list = await screen.findByRole('list', { name: 'The Git repository has settings that can run commands' })
    expect(within(list).getByText('include.path')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Use as vault' })).toBeDisabled()
    // Not shown twice as a generic error.
    expect(screen.queryByText('adoption_unsafe_git_config')).not.toBeInTheDocument()
    // After removing the keys on the host, "Try again" clears the refusal.
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Use as vault' })).toBeEnabled())
    expect(screen.queryByRole('list', { name: /settings that can run commands/ })).not.toBeInTheDocument()
  })

  it('test_unsafe_config_keys_of_other_errors_is_null', () => {
    expect(unsafeConfigKeysOf(null)).toBeNull()
    expect(unsafeConfigKeysOf(new Error('adoption_unsafe_git_config'))).toBeNull()
  })
})
