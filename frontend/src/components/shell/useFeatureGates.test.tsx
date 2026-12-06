import { renderHook, screen } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import {
  capabilitiesFixture,
  createTestQueryClient,
  renderWithProviders,
  seedShell,
  statusFixture,
} from '@/components/shell/testing'
import { FEATURE_GATE_NAMES, featureGates, useFeatureGates } from '@/components/shell/useFeatureGates'
import { initUi } from '@/lib/store'
import { mockApi } from '@/test/api'
import { Component as AssistantPage } from '@/pages/Assistant'
import { Component as WorkspacePage } from '@/pages/Workspace'

const claudeOff = statusFixture({
  claude: { enabled: false, model: 'claude-sonnet-5-5', reason: 'no_api_key', last_error: null },
})

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('useFeatureGates', () => {
  it('test_shell_claude_disabled_disables_assistant_input_only', () => {
    mockApi({})
    const client = createTestQueryClient()
    seedShell(client, claudeOff)
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result } = renderHook(() => useFeatureGates(), { wrapper })
    expect(result.current.assistant).toMatch(/no API key/)
    expect(result.current.suggest).toBe(result.current.assistant)
    for (const name of FEATURE_GATE_NAMES) {
      if (name !== 'assistant' && name !== 'suggest') expect(result.current[name], name).toBeNull()
    }

    const page = renderWithProviders(<AssistantPage />, { client })
    const input = screen.getByRole('textbox', { name: 'Question' })
    expect(input).toBeDisabled()
    expect(input).toHaveAccessibleDescription(/ANTHROPIC_API_KEY/)
    page.unmount()

    renderWithProviders(<WorkspacePage />, { client })
    expect(screen.getByRole('button', { name: 'New note (Quick Capture)' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Clip a web page' })).toBeEnabled()
  })

  it('test_assistant_input_enabled_when_claude_enabled', () => {
    mockApi({})
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<AssistantPage />, { client })
    expect(screen.getByRole('textbox', { name: 'Question' })).toBeEnabled()
  })

  it('test_gates_no_active_profile_disables_profile_features', () => {
    const gates = featureGates(statusFixture({ active_profile: null }), capabilitiesFixture(), 'en')
    for (const name of ['quickCapture', 'batchImport', 'presets', 'lineage', 'analysis', 'auditRun'] as const) {
      expect(gates[name], name).toBe('No active profile. Choose one in Settings.')
    }
    expect(gates.webClip).toBeNull()
    expect(gates.assistant).toBeNull()
  })

  it('test_gates_read_only_disables_every_write', () => {
    const gates = featureGates(statusFixture({ vault: 'read_only' }), capabilitiesFixture(), 'ko')
    for (const name of [
      'write',
      'quickCapture',
      'batchImport',
      'webClip',
      'analysis',
      'auditRun',
      'pptRescan',
      'suggest',
    ] as const) {
      expect(gates[name], name).toBe('볼트가 읽기 전용입니다.')
    }
    expect(gates.assistant).toBeNull()
  })

  it('test_gates_tools_and_roots_from_capabilities_with_reasons', () => {
    const capabilities = capabilitiesFixture({
      tools: {
        knap: false,
        clip_bridge: false,
        ppt_render: false,
        reasons: { knap: 'knap 0.5.0 found', ppt_render: 'soffice missing' },
      },
      roots: { raw: { mounted: false, host_display: null }, ppt_watch: { mounted: false, host_display: null } },
    })
    const gates = featureGates(statusFixture(), capabilities, 'en')
    expect(gates.quickCapture).toBe('The template engine is unavailable: knap 0.5.0 found')
    expect(gates.templateValidate).toBe(gates.quickCapture)
    expect(gates.webClip).toBe('The web clipper is unavailable: no reason given')
    expect(gates.pptRender).toBe('Slide rendering is unavailable: soffice missing')
    expect(gates.analysis).toBe('The raw data folder is not mounted.')
    expect(gates.pptRescan).toBe('The PPT folder is not mounted.')
  })

  it('test_gates_index_building_marks_index_reads', () => {
    expect(featureGates(statusFixture({ index: 'building' }), capabilitiesFixture(), 'en').index).toBe(
      'The search index is being built.',
    )
    expect(featureGates(undefined, undefined, 'en').index).toBeNull()
  })
})
