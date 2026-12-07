// 05 3.14 (guardrails.py). Read-only: nothing edits rules.yaml or the audit log.

import { apiGet } from '@/api/client'
import type { AuditLogPage, AuditLogParams, GuardrailRules } from '@/api/types'

export function getGuardrailRules(signal?: AbortSignal): Promise<GuardrailRules> {
  return apiGet('/api/guardrails/rules', undefined, { signal })
}

/** Default limit 200, at most 1,000; page with `before_seq: next_before_seq`. */
export function getGuardrailAuditLog(params: AuditLogParams = {}, signal?: AbortSignal): Promise<AuditLogPage> {
  return apiGet('/api/guardrails/audit-log', params, { signal })
}
