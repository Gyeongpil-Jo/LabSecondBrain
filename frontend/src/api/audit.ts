// 05 3.14 (audit.py).

import { apiGet, apiSend } from '@/api/client'
import type { AuditReport, AuditSummary, ItemList, JobResponse } from '@/api/types'

/** Overview KPIs, computed per request. */
export function getAuditSummary(signal?: AbortSignal): Promise<AuditSummary> {
  return apiGet('/api/audit/summary', undefined, { signal })
}

/** "주간 점검 즉시 실행" (202). */
export function runAudit(): Promise<JobResponse> {
  return apiSend('POST', '/api/audit/run')
}

/** Newest date first; default limit 20. */
export function listAuditReports(limit?: number, signal?: AbortSignal): Promise<ItemList<AuditReport>> {
  return apiGet('/api/audit/reports', { limit }, { signal })
}
