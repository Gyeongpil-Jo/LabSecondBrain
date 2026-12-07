import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { TemplatesInfo } from '@/api/types'
import {
  filterCommands,
  isPaletteShortcut,
  setPaletteSave,
  type PaletteCommand,
} from '@/components/shell/CommandPalette'
import { createTestQueryClient, renderRoutes, seedShell, statusFixture } from '@/components/shell/testing'
import { getUi, initUi, setUi } from '@/lib/store'
import { routes } from '@/router'
import { json, mockApi } from '@/test/api'
import { installFakeWebSocket } from '@/test/ws'

const templates: TemplatesInfo = {
  profile_id: 'computational-sim',
  entities: [
    {
      type: 'system',
      label: { ko: '계 구성', en: 'System' },
      template: 'system.knap.md',
      quick_capture: true,
      name_input: false,
    },
    {
      type: 'sim_run',
      label: { ko: '런', en: 'Run' },
      template: 'sim_run.knap.md',
      quick_capture: false,
      name_input: false,
    },
  ],
  quick_actions: [
    {
      id: 'set_system_status',
      title: { ko: '계 상태 변경', en: 'Set system status' },
      action: 'patch',
      entity: 'system',
    },
  ],
}

function setup(status = statusFixture()) {
  installFakeWebSocket()
  const api = mockApi({
    'GET /api/jobs': json({ items: [], total: 0, limit: 50, offset: 0 }),
    'GET /api/templates': json(templates),
    'GET /api/notes/names': json({
      items: [
        { name: 'SYS-001', path: '17_Systems/SYS-001.md', title: 'SYS-001', type: 'system', ext: 'md', unique: true },
      ],
    }),
  })
  const client = createTestQueryClient()
  seedShell(client, status)
  const rendered = renderRoutes(routes, { client, path: '/approvals' })
  return { api, ...rendered }
}

function optionTexts(): string[] {
  return screen.queryAllByRole('option').map((option) => option.textContent ?? '')
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('CommandPalette', () => {
  it('test_palette_opens_on_mod_k_and_filters_by_keyword_in_both_languages', async () => {
    const { router } = setup()
    await screen.findByRole('heading', { name: 'Approvals' })

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const input = await screen.findByPlaceholderText('Type a command or search notes…')
    await userEvent.type(input, '계보')
    await waitFor(() => expect(optionTexts()).toContain('Go to Lineage'))
    expect(optionTexts()).not.toContain('Go to Tables')

    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/lineage'))
    expect(getUi().paletteOpen).toBe(false)

    act(() => setUi({ language: 'ko' }))
    fireEvent.keyDown(window, { key: 'K', ctrlKey: true })
    await userEvent.type(await screen.findByPlaceholderText('명령을 입력하거나 노트를 찾기…'), 'tables')
    await waitFor(() => expect(optionTexts()).toContain('표(으)로 이동'))
    expect(optionTexts()).not.toContain('계보(으)로 이동')
  })

  it('test_palette_mac_uses_meta_k_and_leaves_ctrl_k_alone', () => {
    const mac = { key: 'k', metaKey: true, ctrlKey: false, altKey: false, shiftKey: false } as KeyboardEvent
    const ctrl = { key: 'k', metaKey: false, ctrlKey: true, altKey: false, shiftKey: false } as KeyboardEvent
    expect(isPaletteShortcut(mac, true)).toBe(true)
    expect(isPaletteShortcut(ctrl, true)).toBe(false)
    expect(isPaletteShortcut(ctrl, false)).toBe(true)
    expect(isPaletteShortcut(mac, false)).toBe(false)
  })

  it('test_palette_disabled_commands_stay_visible_with_reason', async () => {
    setup(statusFixture({ active_profile: null }))
    await screen.findByRole('heading', { name: 'Approvals' })
    act(() => setUi({ paletteOpen: true }))
    await userEvent.type(await screen.findByRole('combobox'), 'quick capture')
    const option = await screen.findByRole('option', { name: /New note \(Quick Capture\)/ })
    expect(option).toHaveAttribute('aria-disabled', 'true')
    expect(option).toHaveTextContent('No active profile. Choose one in Settings.')
  })

  it('test_palette_entity_and_action_commands_open_quick_capture_modal', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Approvals' })
    act(() => setUi({ paletteOpen: true }))
    await userEvent.type(await screen.findByRole('combobox'), '계 구성')
    await userEvent.click(await screen.findByRole('option', { name: 'New System' }))
    expect(getUi().modal).toEqual({ kind: 'quickCapture', form: { kind: 'entity', id: 'system' } })
    expect(await screen.findByRole('dialog', { name: 'Quick Capture' })).toBeInTheDocument()
  })

  it('test_palette_two_characters_search_note_names_and_open_note', async () => {
    const { api, router } = setup()
    await screen.findByRole('heading', { name: 'Approvals' })
    act(() => setUi({ paletteOpen: true }))
    await userEvent.type(await screen.findByRole('combobox'), 'SYS-0')
    await userEvent.click(await screen.findByRole('option', { name: /SYS-001/ }))
    await waitFor(() => expect(router.state.location.search).toBe('?path=17_Systems%2FSYS-001.md'))
    expect(api.last('GET /api/notes/names')?.query.get('q')).toBe('SYS-0')
    expect(api.last('GET /api/notes/names')?.query.get('limit')).toBe('20')
  })

  it('test_palette_save_runs_registered_handler', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Approvals' })
    const save = vi.fn()
    const clear = setPaletteSave(save)
    act(() => setUi({ paletteOpen: true }))
    await userEvent.type(await screen.findByRole('combobox'), 'save')
    await userEvent.click(await screen.findByRole('option', { name: 'Save the open note or canvas' }))
    expect(save).toHaveBeenCalledTimes(1)
    clear()
  })

  it('test_filter_commands_matches_label_and_keywords_case_insensitively', () => {
    const commands: PaletteCommand[] = [
      { id: 'a', label: 'Go to Lineage', keywords: ['계보'], run: () => {} },
      { id: 'b', label: 'Go to Tables', keywords: ['표'], run: () => {} },
    ]
    expect(filterCommands(commands, 'LINEAGE').map((c) => c.id)).toEqual(['a'])
    expect(filterCommands(commands, '표').map((c) => c.id)).toEqual(['b'])
    expect(filterCommands(commands, '  ').map((c) => c.id)).toEqual(['a', 'b'])
  })
})
