// Text for the codes the capture flows receive without a shared catalogue: batch import row codes
// (03 2.3) and knap template warnings (03 2.1) in RenderPreview.warnings and batch row warnings.
// The messages live in i18n/parts/capture.ts (capture.rowCode.*, capture.templateWarning.*).

import { codeMessage, hasCodeMessage, translate, type Language } from '@/i18n'
import { captureEn } from '@/i18n/parts/capture'

type RowCode = keyof typeof captureEn.rowCode
type TemplateWarningCode = keyof typeof captureEn.templateWarning

function isRowCode(code: string): code is RowCode {
  return Object.hasOwn(captureEn.rowCode, code)
}

function isTemplateWarningCode(code: string): code is TemplateWarningCode {
  return Object.hasOwn(captureEn.templateWarning, code)
}

/** A row code's message: capture.rowCode.<code>, else error.<code>, else the code itself. */
export function rowCodeText(language: Language, code: string): string {
  if (isRowCode(code)) return translate(language, `capture.rowCode.${code}`)
  return hasCodeMessage('error', code) ? codeMessage(language, 'error', code) : code
}

/** `line:column CODE: message` (backend note_creation) or a bare `CODE`. */
const WARNING_LINE = /^(?:(\d+):(\d+) )?([A-Z][A-Z0-9_]*)(?:: [\s\S]*)?$/

export type TemplateWarningText = {
  /** What to show: the localized message, or the warning as sent when its code is unknown. */
  text: string
  /** The warning as the server sent it (knap's own message included), for a tooltip. */
  raw: string
}

/** A template warning in the UI language; an unknown code or free text is shown as sent. */
export function templateWarning(language: Language, raw: string): TemplateWarningText {
  const match = WARNING_LINE.exec(raw.trim())
  const code = match?.[3]
  if (match === null || code === undefined || !isTemplateWarningCode(code)) return { text: raw, raw }
  const message = translate(language, `capture.templateWarning.${code}`)
  const [, line, column] = match
  if (line === undefined || column === undefined) return { text: message, raw }
  return { text: translate(language, 'capture.templateWarningAt', { line, column, text: message }), raw }
}
