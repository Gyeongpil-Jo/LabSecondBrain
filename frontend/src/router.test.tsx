import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  capabilitiesFixture,
  createTestQueryClient,
  renderRoutes,
  seedShell,
  statusFixture,
} from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { routes } from '@/router'
import { json, mockApi } from '@/test/api'
import { installFakeWebSocket } from '@/test/ws'

function setup(path: string, status = statusFixture()) {
  installFakeWebSocket()
  const api = mockApi({
    'GET /api/jobs': json({ items: [], total: 0, limit: 50, offset: 0 }),
    'GET /api/templates': json({ profile_id: 'computational-sim', entities: [], quick_actions: [] }),
    'GET /api/settings': json({ paths: { vault: './data/vault', raw: null, ppt_watch: null, user_profiles: null } }),
    'GET /api/vault/adoption': json({ preview: { md_files: 3 }, profiles: [] }),
  })
  const client = createTestQueryClient()
  seedShell(client, status, capabilitiesFixture())
  return { api, ...renderRoutes(routes, { client, path }) }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('router', () => {
  it('test_router_unknown_path_shows_not_found_inside_shell', async () => {
    setup('/no/such/page')
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Main navigation' })).toBeInTheDocument()
  })

  it('test_router_nav_rail_lists_seven_screens_and_loads_lazy_page', async () => {
    const { router } = setup('/')
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Main navigation' })
    expect(
      within(nav)
        .getAllByRole('link')
        .map((link) => link.getAttribute('href')),
    ).toEqual(['/', '/workspace', '/approvals', '/tables', '/lineage', '/assistant', '/settings'])
    await userEvent.click(within(nav).getByRole('link', { name: 'Tables' }))
    expect(await screen.findByRole('heading', { name: 'Tables' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/tables')
  })

  it('test_router_language_toggle_switches_labels_and_html_lang', async () => {
    setup('/settings')
    await screen.findByRole('heading', { name: 'Settings' })
    await userEvent.click(screen.getByRole('button', { name: 'Switch language to Korean' }))
    expect(await screen.findByRole('heading', { name: '설정' })).toBeInTheDocument()
    expect(document.documentElement.lang).toBe('ko')
  })

  it('test_shell_adoption_required_shows_gate_instead_of_routes', async () => {
    setup('/workspace', statusFixture({ vault: 'adoption_required' }))
    expect(await screen.findByRole('heading', { name: 'Use this folder as a vault' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Main navigation' })).not.toBeInTheDocument()
  })

  it('test_shell_vault_unavailable_shows_full_screen_error_with_vault_path', async () => {
    setup('/', statusFixture({ vault: 'unavailable' }))
    expect(await screen.findByRole('heading', { name: 'The vault is unavailable' })).toBeInTheDocument()
    expect(await screen.findByText('./data/vault')).toBeInTheDocument()
  })

  it('test_shell_banners_follow_status', async () => {
    setup('/', statusFixture({ vault: 'read_only', git: 'locked', index: 'building', active_profile: null }))
    await screen.findByRole('heading', { name: 'Overview' })
    expect(screen.getByRole('alert')).toHaveTextContent('Automatic writes suspended: the Git repository is locked')
    expect(screen.getByText(/Read-only/)).toBeInTheDocument()
    expect(screen.getByText(/Building the search index/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Choose a profile' })).toHaveAttribute('href', '/settings?tab=profiles')
  })
})
