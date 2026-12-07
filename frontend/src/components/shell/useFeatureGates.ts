// Disabled reasons for features that depend on server state (06 2.4). A value
// is null when the feature is available and otherwise the translated reason
// that the disabled control shows as its tooltip or hint.

import type { Capabilities, Status } from '@/api/types'
import { translate, useLanguage, type Language } from '@/i18n'
import { useCapabilities, useStatus } from '@/components/shell/useShellData'

export type FeatureGate = string | null

export type FeatureGates = {
  /** Any human write: editor, Properties, trash, decisions (read_only). */
  write: FeatureGate
  /** Areas that read the index: search, name suggestions, note.open in the palette. */
  index: FeatureGate
  quickCapture: FeatureGate
  batchImport: FeatureGate
  templateValidate: FeatureGate
  webClip: FeatureGate
  presets: FeatureGate
  lineage: FeatureGate
  /** "분석 실행" and re-analysis. */
  analysis: FeatureGate
  auditRun: FeatureGate
  pptRescan: FeatureGate
  /** The Assistant question input. */
  assistant: FeatureGate
  /** "추천 실행" in Approvals. */
  suggest: FeatureGate
  /** Slide images; the slide text is still shown. */
  pptRender: FeatureGate
}

export const FEATURE_GATE_NAMES = [
  'write',
  'index',
  'quickCapture',
  'batchImport',
  'templateValidate',
  'webClip',
  'presets',
  'lineage',
  'analysis',
  'auditRun',
  'pptRescan',
  'assistant',
  'suggest',
  'pptRender',
] as const satisfies readonly (keyof FeatureGates)[]

function first(...reasons: FeatureGate[]): FeatureGate {
  return reasons.find((reason) => reason !== null) ?? null
}

/**
 * The gates for a status and capabilities snapshot. Unknown values (still
 * loading) leave the dependent features enabled; the server refuses anyway.
 */
export function featureGates(
  status: Status | undefined,
  capabilities: Capabilities | undefined,
  language: Language,
): FeatureGates {
  const reasonFor = (name: string): string => capabilities?.tools.reasons[name] ?? translate(language, 'gate.noReason')
  const write = status?.vault === 'read_only' ? translate(language, 'gate.readOnly') : null
  const profile = status !== undefined && status.active_profile === null ? translate(language, 'gate.noProfile') : null
  const index = status?.index === 'building' ? translate(language, 'gate.indexBuilding') : null
  const claude = status !== undefined && !status.claude.enabled ? translate(language, 'gate.claudeNoApiKey') : null
  const tools = capabilities?.tools
  const knap = tools?.knap === false ? translate(language, 'gate.knapUnavailable', { reason: reasonFor('knap') }) : null
  const clip =
    tools?.clip_bridge === false
      ? translate(language, 'gate.clipBridgeUnavailable', { reason: reasonFor('clip_bridge') })
      : null
  const render =
    tools?.ppt_render === false
      ? translate(language, 'gate.pptRenderUnavailable', { reason: reasonFor('ppt_render') })
      : null
  const raw = capabilities?.roots.raw.mounted === false ? translate(language, 'gate.rawUnmounted') : null
  const pptWatch =
    capabilities?.roots.ppt_watch.mounted === false ? translate(language, 'gate.pptWatchUnmounted') : null

  return {
    write,
    index,
    quickCapture: first(write, profile, knap),
    batchImport: first(write, profile, knap),
    templateValidate: knap,
    webClip: first(write, clip),
    presets: profile,
    lineage: profile,
    analysis: first(write, profile, raw),
    auditRun: first(write, profile),
    pptRescan: first(write, pptWatch),
    assistant: claude,
    suggest: first(write, claude),
    pptRender: render,
  }
}

/** The gates from the cached status and capabilities queries. */
export function useFeatureGates(): FeatureGates {
  const language = useLanguage()
  const status = useStatus().data
  const capabilities = useCapabilities().data
  return featureGates(status, capabilities, language)
}
