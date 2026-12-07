import { act, renderHook } from '@testing-library/react'
import {
  applyTheme,
  dismissNotice,
  getUi,
  initUi,
  pushNotice,
  resolveTheme,
  setUi,
  UI_STORAGE_KEY,
  useUi,
} from '@/lib/store'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.className = ''
  initUi()
})

describe('lib/store', () => {
  it('test_store_defaults_without_saved_state', () => {
    const state = getUi()
    expect(state.theme).toBe('system')
    expect(state.language).toBe(navigator.language.toLowerCase().startsWith('ko') ? 'ko' : 'en')
    expect(state.panelWidths).toEqual({})
    expect(state.paletteOpen).toBe(false)
    expect(state.modal).toBeNull()
  })

  it('test_store_persists_theme_language_and_panel_widths_only', () => {
    setUi({ theme: 'dark', language: 'ko', panelWidths: { left: 280 }, paletteOpen: true, modal: { kind: 'webClip' } })
    const saved = JSON.parse(localStorage.getItem(UI_STORAGE_KEY) ?? 'null') as unknown
    expect(saved).toEqual({ theme: 'dark', language: 'ko', panelWidths: { left: 280 } })
  })

  it('test_store_restores_persisted_values_on_init', () => {
    localStorage.setItem(
      UI_STORAGE_KEY,
      JSON.stringify({ theme: 'light', language: 'ko', panelWidths: { right: 320 } }),
    )
    initUi()
    expect(getUi()).toMatchObject({ theme: 'light', language: 'ko', panelWidths: { right: 320 }, paletteOpen: false })
  })

  it('test_store_unreadable_saved_state_falls_back_to_defaults', () => {
    localStorage.setItem(UI_STORAGE_KEY, '{not json')
    initUi()
    expect(getUi().theme).toBe('system')
    localStorage.setItem(UI_STORAGE_KEY, JSON.stringify({ theme: 'neon', language: 'fr', panelWidths: { a: 'x' } }))
    initUi()
    expect(getUi()).toMatchObject({ theme: 'system', panelWidths: {} })
    expect(['ko', 'en']).toContain(getUi().language)
  })

  it('test_store_use_ui_rerenders_on_selected_change', () => {
    const { result } = renderHook(() => useUi((state) => state.paletteOpen))
    expect(result.current).toBe(false)
    act(() => setUi({ paletteOpen: true }))
    expect(result.current).toBe(true)
  })

  it('test_store_theme_change_sets_html_class_and_language_sets_lang', () => {
    setUi({ theme: 'dark' })
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(document.documentElement.classList.contains('light')).toBe(false)
    setUi({ theme: 'light' })
    expect(document.documentElement.classList.contains('light')).toBe(true)
    setUi({ language: 'ko' })
    expect(document.documentElement.lang).toBe('ko')
  })

  it('test_apply_theme_system_follows_media_query', () => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('dark'), media: query }))
    expect(resolveTheme('system')).toBe('dark')
    applyTheme('system')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })

  it('test_notices_push_and_dismiss', () => {
    const id = pushNotice('warning', 'Something')
    expect(getUi().notices).toEqual([{ id, tone: 'warning', text: 'Something' }])
    dismissNotice(id)
    expect(getUi().notices).toEqual([])
  })
})
