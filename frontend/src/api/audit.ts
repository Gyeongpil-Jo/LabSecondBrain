// 05 3.14 (audit.py).

import { apiGet, apiSend } from '@/api/client'
import type { AuditReport, AuditSummary, ItemList, JobResponse } from '@/api/types'

/** Overview KPIs, computed per request. 503 index_not_ready; 409 no_active_profile. */
export function getAuditSummary(signal?: AbortSignal): Promise<AuditSummary> {
  return apiGet('/api/audit/summary', undefined, { signal })
}

/** "주간 점검 즉시 실행" (202). 503 workers_unavailable. */
export function runAudit(): Promise<JobResponse> {
  return apiSend('POST', '/api/audit/run')
}

/** Newest date first; default limit 20 (at most 500). `date`, `profile`, `sha256` may be null. */
export function listAuditReports(limit?: number, signal?: AbortSignal): Promise<ItemList<AuditReport>> {
  return apiGet('/api/audit/reports', { limit }, { signal })
}
