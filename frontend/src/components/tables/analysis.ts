// The "분석 실행" decision of 06 9.4 / 05 3.7 for one table row.

import type { PendingMeasurement, TableRow, Waiver } from '@/api/types'
import { codeMessage, translate, type Language, type PlainMessageKey } from '@/i18n'
import type { AnalysisBlock } from '@/lib/columns'

/** 05 3.7: POST /api/measurements/run takes 1–100 paths. */
export const MAX_RUN_PATHS = 100

/** The one blocked value that does not stop a manual run: the screen asks first (03 3.2). */
export const ROLLBACK_HOLD = 'rollback_hold'

/** Conditions a user may waive on re-analysis (05 3.7); needs_path never is. */
export const WAIVABLE: readonly Waiver[] = ['overwrite', 'missing_conditions']

export function isWaiver(code: string): code is Waiver {
  return (WAIVABLE as readonly string[]).includes(code)
}

export type RowAnalysis =
  /** An analysis-entity row whose state field holds the pending value. */
  | { state: 'pending'; blocked: string | null; runnable: boolean; confirm: boolean }
  /** An analysis-entity row in any other state (e.g. processed). */
  | { state: 'other' }

/**
 * null when the row is not an analysis target. A pending row is runnable when
 * nothing blocks it or only rollback_hold does (that one asks for
 * confirmation); needs_path and every other blocked value disable the button.
 */
export function rowAnalysis(
  row: TableRow,
  analysis: AnalysisBlock | null,
  pending: ReadonlyMap<string, PendingMeasurement>,
): RowAnalysis | null {
  if (analysis === null || row.type !== analysis.entity) return null
  if (row.values[analysis.stateField] !== analysis.pendingValue) return { state: 'other' }
  const blocked = pending.get(row.path)?.blocked ?? null
  const hold = blocked === ROLLBACK_HOLD
  return { state: 'pending', blocked, runnable: blocked === null || hold, confirm: hold }
}

const BLOCKED_KEYS: Readonly<Record<string, PlainMessageKey>> = {
  needs_path: 'tables.blocked.needs_path',
  missing_conditions: 'tables.blocked.missing_conditions',
  overwrite: 'tables.blocked.overwrite',
  rollback_hold: 'tables.blocked.rollback_hold',
  no_plugin: 'tables.blocked.no_plugin',
  plugin_untrusted: 'tables.blocked.plugin_untrusted',
  not_analyzable: 'tables.blocked.not_analyzable',
}

/** Text for a blocked / rejected / condition code; raw_* and unknown codes go through error.<code>. */
export function blockedText(language: Language, code: string): string {
  const key = BLOCKED_KEYS[code]
  return key === undefined ? codeMessage(language, 'error', code) : translate(language, key)
}
