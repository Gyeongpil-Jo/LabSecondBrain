import { ApiError } from '@/api/client'
import { CODE_NAMESPACES, ERROR_CODES } from '@/api/codes'
import { en } from '@/i18n/en'
import {
  codeMessage,
  errorMessage,
  isMessageKey,
  localize,
  placeholdersOf,
  translate,
  type MessageKey,
  type Messages,
} from '@/i18n'
import { ko } from '@/i18n/ko'
import backendErrorCodes from '@/test/backend-error-codes.json'
import { approvalsEn, approvalsKo } from '@/i18n/parts/approvals'
import { assistantEn, assistantKo } from '@/i18n/parts/assistant'
import { captureEn, captureKo } from '@/i18n/parts/capture'
import { editorEn, editorKo } from '@/i18n/parts/editor'
import { lineageEn, lineageKo } from '@/i18n/parts/lineage'
import { markdownEn, markdownKo } from '@/i18n/parts/markdown'
import { overviewEn, overviewKo } from '@/i18n/parts/overview'
import { settingsEn, settingsKo } from '@/i18n/parts/settings'
import { tablesEn, tablesKo } from '@/i18n/parts/tables'
import { workspaceEn, workspaceKo } from '@/i18n/parts/workspace'

/** Every screen-area part file (i18n/parts/<area>.ts), keyed by its namespace in en.ts / ko.ts. */
const PARTS: Readonly<Record<string, readonly [en: object, ko: object]>> = {
  markdown: [markdownEn, markdownKo],
  editor: [editorEn, editorKo],
  workspace: [workspaceEn, workspaceKo],
  tables: [tablesEn, tablesKo],
  lineage: [lineageEn, lineageKo],
  approvals: [approvalsEn, approvalsKo],
  assistant: [assistantEn, assistantKo],
  overview: [overviewEn, overviewKo],
  settings: [settingsEn, settingsKo],
  capture: [captureEn, captureKo],
}

function leafKeys(node: object, prefix = ''): string[] {
  return Object.entries(node).flatMap(([key, value]) =>
    typeof value === 'string' ? [`${prefix}${key}`] : leafKeys(value as object, `${prefix}${key}.`),
  )
}

function get(messages: Messages, key: string): string | undefined {
  const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], messages)
  return typeof value === 'string' ? value : undefined
}

describe('i18n', () => {
  it('test_i18n_ko_and_en_have_same_placeholders', () => {
    const enKeys = leafKeys(en)
    expect(leafKeys(ko).sort()).toEqual([...enKeys].sort())
    for (const key of enKeys) {
      expect(placeholdersOf(get(ko, key) ?? ''), key).toEqual(placeholdersOf(get(en, key) ?? ''))
    }
  })

  it('test_i18n_parts_are_wired_as_namespaces_with_same_keys_and_placeholders', () => {
    for (const [area, [partEn, partKo]] of Object.entries(PARTS)) {
      expect((en as Record<string, unknown>)[area], `en.${area}`).toBe(partEn)
      expect((ko as Record<string, unknown>)[area], `ko.${area}`).toBe(partKo)
      const enKeys = leafKeys(partEn)
      expect(leafKeys(partKo).sort(), area).toEqual([...enKeys].sort())
      for (const key of enKeys) {
        const full = `${area}.${key}`
        expect(placeholdersOf(get(ko, full) ?? ''), full).toEqual(placeholdersOf(get(en, full) ?? ''))
      }
      expect(get(en, `${area}.title`), `en ${area}.title`).toMatch(/\S/)
      expect(get(ko, `${area}.title`), `ko ${area}.title`).toMatch(/\S/)
    }
  })

  it('test_i18n_part_keys_are_message_keys', () => {
    const key: MessageKey = 'tables.title'
    expect(translate('en', key)).toBe('Tables')
    expect(translate('ko', 'workspace.title')).toBe('작업 공간')
    expect(codeMessage('en', 'lineage', 'missing_parent')).toBe('A required parent link is empty.')
  })

  it('test_i18n_every_known_code_has_message', () => {
    for (const [namespace, codes] of Object.entries(CODE_NAMESPACES)) {
      for (const code of codes) {
        const key = `${namespace}.${code}`
        expect(get(en, key), `en ${key}`).toMatch(/\S/)
        expect(get(ko, key), `ko ${key}`).toMatch(/\S/)
      }
    }
  })

  it('test_i18n_every_backend_error_code_has_message', () => {
    // src/test/backend-error-codes.json is generated from backend/api/errors.py (see src/README.md).
    expect(backendErrorCodes.codes.length).toBeGreaterThan(100)
    const missing = backendErrorCodes.codes.filter((code) => !(ERROR_CODES as readonly string[]).includes(code))
    expect(missing, 'codes of backend/api/errors.py missing from api/codes.ts ERROR_CODES').toEqual([])
    for (const code of backendErrorCodes.codes) {
      expect(get(en, `error.${code}`), `en error.${code}`).toMatch(/\S/)
      expect(get(ko, `error.${code}`), `ko error.${code}`).toMatch(/\S/)
    }
  })

  it('test_codes_lists_have_no_duplicates', () => {
    for (const codes of Object.values(CODE_NAMESPACES)) expect(new Set(codes).size).toBe(codes.length)
    expect(ERROR_CODES).toEqual(expect.arrayContaining(['client_network', 'client_timeout', 'client_bad_response']))
  })

  it('test_translate_fills_placeholders_in_each_language', () => {
    expect(translate('en', 'palette.goTo', { page: 'Lineage' })).toBe('Go to Lineage')
    expect(translate('ko', 'palette.goTo', { page: '계보' })).toBe('계보(으)로 이동')
    expect(translate('ko', 'nav.workspace')).toBe('작업 공간')
  })

  it('test_translate_wrong_keys_and_params_are_compile_errors', () => {
    const key: MessageKey = 'palette.goTo'
    expect(isMessageKey(key)).toBe(true)
    expect(isMessageKey('nav.nope')).toBe(false)
    // @ts-expect-error unknown key
    translate('en', 'nav.nope')
    // @ts-expect-error missing params object
    translate('en', 'palette.goTo')
    // @ts-expect-error wrong placeholder name
    translate('en', 'palette.goTo', { pag: 'x' })
    // @ts-expect-error message takes no params
    translate('en', 'nav.workspace', { extra: 1 })
  })

  it('test_code_message_unknown_code_falls_back_with_code', () => {
    expect(codeMessage('en', 'error', 'write_conflict')).toBe('The file changed on disk since you opened it.')
    expect(codeMessage('en', 'error', 'brand_new_code')).toBe('Unexpected error (brand_new_code).')
    expect(codeMessage('ko', 'error', 'constructor')).toBe('알 수 없는 오류입니다(constructor).')
    expect(codeMessage('en', 'notification', 'ppt_failed', { code: 'encrypted' })).toBe(
      'A slide deck could not be imported: encrypted',
    )
    expect(codeMessage('en', 'notification', 'ppt_failed')).toBe('A slide deck could not be imported: —')
  })

  it('test_error_message_uses_api_error_code_not_message', () => {
    const error = new ApiError({ status: 409, code: 'name_conflict', message: 'English server text' })
    expect(errorMessage('ko', error)).toBe('같은 이름의 노트가 이미 있습니다.')
    expect(errorMessage('en', new TypeError('x'))).toBe('Unexpected error (TypeError).')
  })

  it('test_localize_picks_language_or_keeps_string', () => {
    expect(localize({ ko: '시료', en: 'Sample' }, 'ko')).toBe('시료')
    expect(localize({ ko: '', en: 'Sample' }, 'ko')).toBe('Sample')
    expect(localize('Raman', 'ko')).toBe('Raman')
    expect(localize(null, 'en')).toBe('')
  })
})
