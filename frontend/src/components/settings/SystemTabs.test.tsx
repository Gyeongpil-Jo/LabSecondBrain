import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { GitStatus, Settings } from '@/api/types'
import { ClaudeTab, fillOrigin } from '@/components/settings/ClaudeTab'
import { EnvTab } from '@/components/settings/EnvTab'
import { GitTab, pushCommand, unsafeConfigCommand } from '@/components/settings/GitTab'
import { capabilitiesFixture, createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

function settings(overrides: Partial<Settings> = {}): Settings {
  return {
    claude: { enabled: false, model: 'claude-sonnet-5-5', reason: 'no_api_key', last_error: 'rate_limited' },
    mcp: {
      http_path: '/mcp',
      snippets: [
        { id: 'claude_code_http', language: 'console', text: 'claude mcp add --transport http lsb {origin}/mcp' },
        { id: 'claude_desktop_json', language: 'json', text: '{"url": "{origin}/mcp"}' },
      ],
    },
    env: { tz: 'Asia/Seoul', watch_mode: 'auto', allowed_hosts: ['localhost', '127.0.0.1'] },
    paths: { vault: './vault', raw: '../raw data', ppt_watch: null, user_profiles: '/srv/profiles' },
    ...overrides,
  }
}

const GIT: GitStatus = {
  state: 'ok',
  branch: 'main',
  head: 'abc1234',
  dirty_files: 2,
  remotes: ['origin'],
  upstream: 'origin/main',
  ahead: 3,
}

function render(ui: React.ReactNode) {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(ui, { client })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Settings system tabs', () => {
  it('test_git_tab_unsafe_config_explains_and_shows_host_command', async () => {
    // unsafe_config answers with no branch, head or remotes and does not name the keys.
    mockApi({
      'GET /api/git/status': json({
        state: 'unsafe_config',
        branch: null,
        head: null,
        dirty_files: 0,
        remotes: [],
        upstream: null,
        ahead: null,
      } satisfies GitStatus),
      'GET /api/settings': json(settings()),
      'GET /api/git/snapshots': json({ items: [] }),
    })
    render(<GitTab />)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'Automatic writes are suspended: the Git repository has settings that can run commands.',
    )
    expect(alert).toHaveTextContent('git -C ./vault config --list --show-scope --no-includes')
    expect(unsafeConfigCommand("../my vault's")).toBe(
      "git -C '../my vault'\\''s' config --list --show-scope --no-includes",
    )
  })

  it('test_git_tab_shows_state_and_push_command_without_push_button', async () => {
    mockApi({
      'GET /api/git/status': json(GIT),
      'GET /api/settings': json(settings()),
      'GET /api/git/snapshots': json({ items: [] }),
    })
    render(<GitTab />)
    expect(await screen.findByText('origin/main')).toBeInTheDocument()
    expect(await screen.findByText('git -C ./vault push')).toBeInTheDocument()
    expect(screen.getByText(/run the command from the folder with compose.yaml/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^push$/i })).toBeNull()
    expect(screen.queryByText(/Automatic writes are suspended/)).toBeNull()
    expect(await screen.findByText('No snapshots yet.')).toBeInTheDocument()
  })

  it('test_push_command_quotes_paths_with_spaces', () => {
    expect(pushCommand('/srv/vault')).toBe('git -C /srv/vault push')
    expect(pushCommand("../my vault's")).toBe("git -C '../my vault'\\''s' push")
  })

  it('test_claude_tab_shows_state_and_fills_origin_in_snippets', async () => {
    mockApi({ 'GET /api/settings': json(settings()) })
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    render(<ClaudeTab />)
    expect(await screen.findByText('Disabled')).toBeInTheDocument()
    expect(screen.getByText('Too many requests. Try again shortly.')).toBeInTheDocument()
    expect(screen.getByText(/There is no screen for the API key/)).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).toBeNull()
    const origin = window.location.origin
    expect(screen.getByText(`claude mcp add --transport http lsb ${origin}/mcp`)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Copy: Claude Desktop (JSON)' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`{"url": "${origin}/mcp"}`))
    expect(fillOrigin('{origin}/a {origin}', 'http://x')).toBe('http://x/a http://x')
  })

  it('test_env_tab_shows_paths_as_given_and_switches_theme_and_language', async () => {
    mockApi({ 'GET /api/settings': json(settings()) })
    const client = createTestQueryClient()
    const capabilities = capabilitiesFixture()
    seedShell(client, undefined, {
      ...capabilities,
      tools: { ...capabilities.tools, clip_bridge: false, reasons: { clip_bridge: 'bridge exited' } },
    })
    renderWithProviders(<EnvTab />, { client })
    expect(await screen.findByText('../raw data')).toBeInTheDocument()
    expect(screen.getByText('./vault')).toBeInTheDocument()
    expect(screen.getByText('/srv/profiles')).toBeInTheDocument()
    expect(screen.getByText('(not set)')).toBeInTheDocument()
    expect(screen.getByText('bridge exited')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Theme'), 'dark')
    expect(getUi().theme).toBe('dark')
    await userEvent.selectOptions(screen.getByLabelText('Language'), 'ko')
    expect(getUi().language).toBe('ko')
    expect(await screen.findByText('호스트 폴더')).toBeInTheDocument()
  })
})
