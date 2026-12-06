// Browser-only UI state (06 2.5): one store on useSyncExternalStore, no
// library. theme, language and panelWidths persist in localStorage under
// `lsb-ui`; paletteOpen, modal and notices live for the page only. Server
// values never go here (TanStack Query owns them).

import { useSyncExternalStore } from 'react'
import type { FormRef } from '@/api/types'
import type { Language } from '@/i18n'

export type Theme = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

/**
 * The open modal and its arguments. Modals whose components belong to later
 * steps are opened through this state; components/shell/ModalHost renders them.
 */
export type ModalState =
  | { kind: 'quickCapture'; form?: FormRef }
  | { kind: 'webClip' }
  | { kind: 'batchImport' }
  | { kind: 'pendingDiff'; pendingId: string; notificationId: string | null }
  | { kind: 'rollbackPreview'; batchId: string }
  | { kind: 'noteChooser'; target: string }
  | null

export type NoticeTone = 'info' | 'success' | 'warning' | 'critical'
/** A transient message shown by the shell (already translated). */
export type Notice = { id: number; tone: NoticeTone; text: string }

export type UiState = {
  theme: Theme
  language: Language
  /** Panel widths in px by panel id. */
  panelWidths: Readonly<Record<string, number>>
  paletteOpen: boolean
  modal: ModalState
  notices: readonly Notice[]
}

export const UI_STORAGE_KEY = 'lsb-ui'

const THEMES: readonly Theme[] = ['light', 'dark', 'system']
const LANGUAGE_CODES: readonly Language[] = ['ko', 'en']
const DARK_QUERY = '(prefers-color-scheme: dark)'

type Persisted = Pick<UiState, 'theme' | 'language' | 'panelWidths'>

function defaultLanguage(): Language {
  const browser = typeof navigator === 'undefined' ? '' : navigator.language
  return browser.toLowerCase().startsWith('ko') ? 'ko' : 'en'
}

function defaults(): UiState {
  return { theme: 'system', language: defaultLanguage(), panelWidths: {}, paletteOpen: false, modal: null, notices: [] }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readWidths(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) return null
  const widths: Record<string, number> = {}
  for (const [id, width] of Object.entries(value)) {
    if (typeof width !== 'number' || !Number.isFinite(width)) return null
    widths[id] = width
  }
  return widths
}

/** Reads the saved part; each field that is missing or malformed keeps its default. */
function readPersisted(): Partial<Persisted> {
  let raw: string | null = null
  try {
    raw = typeof localStorage === 'undefined' ? null : localStorage.getItem(UI_STORAGE_KEY)
  } catch {
    return {}
  }
  if (raw === null) return {}
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return {}
  }
  if (!isRecord(value)) return {}
  const saved: Partial<Persisted> = {}
  if (THEMES.includes(value.theme as Theme)) saved.theme = value.theme as Theme
  if (LANGUAGE_CODES.includes(value.language as Language)) saved.language = value.language as Language
  const widths = readWidths(value.panelWidths)
  if (widths !== null) saved.panelWidths = widths
  return saved
}

function writePersisted(state: UiState): void {
  const persisted: Persisted = { theme: state.theme, language: state.language, panelWidths: state.panelWidths }
  try {
    localStorage.setItem(UI_STORAGE_KEY, JSON.stringify(persisted))
  } catch {
    // Storage full or disabled: the value still applies for this page.
  }
}

let state: UiState = { ...defaults(), ...readPersisted() }
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) listener()
}

export function getUi(): UiState {
  return state
}

export function subscribeUi(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Merges `patch` into the state, persists the saved part and applies theme and language to <html>. */
export function setUi(patch: Partial<UiState>): void {
  const next: UiState = { ...state, ...patch }
  const changed = (Object.keys(patch) as (keyof UiState)[]).some((key) => next[key] !== state[key])
  if (!changed) return
  const previous = state
  state = next
  if (
    previous.theme !== next.theme ||
    previous.language !== next.language ||
    previous.panelWidths !== next.panelWidths
  ) {
    writePersisted(next)
  }
  if (previous.theme !== next.theme) applyTheme(next.theme)
  if (previous.language !== next.language) applyLanguage(next.language)
  emit()
}

/**
 * Subscribes a component to one slice of the state. The selector must return a
 * stored value or a primitive, not a new object per call.
 */
export function useUi<T>(select: (state: UiState) => T): T {
  return useSyncExternalStore(
    subscribeUi,
    () => select(state),
    () => select(state),
  )
}

/** Re-reads the saved part from localStorage and resets the rest; for start-up and tests. */
export function initUi(overrides: Partial<UiState> = {}): void {
  state = { ...defaults(), ...readPersisted(), ...overrides }
  emit()
}

function prefersDark(): boolean {
  return (
    typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches
  )
}

export function resolveTheme(theme: Theme): ResolvedTheme {
  if (theme === 'system') return prefersDark() ? 'dark' : 'light'
  return theme
}

/**
 * Sets `dark` or `light` on <html> (06 2.5). main.tsx calls it before the first
 * render because the CSP forbids an inline script in index.html.
 */
export function applyTheme(theme: Theme = state.theme): void {
  if (typeof document === 'undefined') return
  const resolved = resolveTheme(theme)
  const root = document.documentElement
  root.classList.toggle('dark', resolved === 'dark')
  root.classList.toggle('light', resolved === 'light')
}

/** <html lang> follows the UI language (06 2.6). */
export function applyLanguage(language: Language = state.language): void {
  if (typeof document === 'undefined') return
  document.documentElement.lang = language
}

/** Re-applies the theme when the OS scheme changes while the theme is `system`. */
export function watchSystemTheme(): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const media = window.matchMedia(DARK_QUERY)
  const onChange = (): void => {
    if (state.theme === 'system') applyTheme('system')
  }
  media.addEventListener('change', onChange)
  return () => media.removeEventListener('change', onChange)
}

/** Switches between light and dark, starting from what is shown now (a `system` theme becomes explicit). */
export function toggleTheme(): void {
  setUi({ theme: resolveTheme(state.theme) === 'dark' ? 'light' : 'dark' })
}

export function toggleLanguage(): void {
  setUi({ language: state.language === 'ko' ? 'en' : 'ko' })
}

let nextNoticeId = 1

/** Shows a transient message in the shell; returns its id. */
export function pushNotice(tone: NoticeTone, text: string): number {
  const id = nextNoticeId
  nextNoticeId += 1
  setUi({ notices: [...state.notices, { id, tone, text }] })
  return id
}

export function dismissNotice(id: number): void {
  if (!state.notices.some((notice) => notice.id === id)) return
  setUi({ notices: state.notices.filter((notice) => notice.id !== id) })
}
