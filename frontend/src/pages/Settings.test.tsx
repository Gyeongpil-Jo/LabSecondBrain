import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { Component as Settings, settingsTabOf } from '@/pages/Settings'
import { json, mockApi } from '@/test/api'

vi.mock('@/components/editor/CodeEditor', () => ({
  CodeEditor: ({ value }: { value: string }) => <pre>{value}</pre>,
}))

function renderAt(path: string) {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<Settings />, { client, path })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Settings page', () => {
  it('test_settings_tab_comes_from_url_and_updates_it', async () => {
    mockApi({
      'GET /api/guardrails/rules': json({ policy: 'ok', load_error: null, rules: {} }),
      'GET /api/guardrails/audit-log': json({ items: [], next_before_seq: null }),
      'GET /api/settings': json({
        claude: { enabled: true, model: 'm', reason: 'ok', last_error: null },
        mcp: { http_path: '/mcp', snippets: [] },
        env: { tz: 'UTC', watch_mode: 'auto', allowed_hosts: [] },
        paths: { vault: null, raw: null, ppt_watch: null, user_profiles: null },
      }),
    })
    const { router } = renderAt('/settings?tab=guardrails')
    expect(screen.getByRole('tab', { name: 'Guardrails' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByText(/Loaded/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Claude and MCP' }))
    expect(router.state.location.search).toBe('?tab=claude')
    expect(await screen.findByText('Enabled')).toBeInTheDocument()
  })

  it('test_settings_profile_param_opens_profile_files', async () => {
    mockApi({
      'GET /api/profiles': json({
        active: 'computational-sim',
        items: [
          {
            id: 'computational-sim',
            name: { ko: '계산 시뮬레이션', en: 'Computational Sim' },
            description: null,
            source: 'builtin',
            valid: true,
            errors: [],
            cloned_from: null,
            active: true,
            editable: false,
            trust: 'not_required',
          },
        ],
      }),
      'GET /api/profiles/:id/files': json({ items: [] }),
    })
    const { router } = renderAt('/settings?profile=computational-sim')
    expect(await screen.findByRole('heading', { name: 'Files of Computational Sim' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Close files' }))
    expect(router.state.location.search).toBe('?tab=profiles')
  })

  it('test_settings_unknown_tab_falls_back_to_profiles', () => {
    expect(settingsTabOf('bogus')).toBe('profiles')
    expect(settingsTabOf(null)).toBe('profiles')
    expect(settingsTabOf('env')).toBe('env')
  })
})
