// 05 3.6 (approvals.py).

import { apiGet, apiSend } from '@/api/client'
import type {
  ApprovalList,
  ApprovalListParams,
  ApprovalSyncResult,
  CandidateDetail,
  JobResponse,
  UnlinkRequest,
} from '@/api/types'

export function listApprovals(params: ApprovalListParams = {}, signal?: AbortSignal): Promise<ApprovalList> {
  return apiGet('/api/approvals', params, { signal })
}

export function getApprovalDetail(path: string, signal?: AbortSignal): Promise<CandidateDetail> {
  return apiGet('/api/approvals/detail', { path }, { signal })
}

/** `ifMatch` is Candidate.sha256. 409 evidence_not_found, write_conflict. `sync` is null without workers. */
export function decideApproval(
  path: string,
  decision: 'approved' | 'rejected',
  ifMatch: string,
): Promise<ApprovalSyncResult> {
  return apiSend('POST', '/api/approvals/decide', { body: { path, decision }, ifMatch })
}

/** "추천 실행" (202). 404 deck_not_found (details.source_path), 409 claude_disabled, 503 workers_unavailable. */
export function suggestLinks(sourcePath: string): Promise<JobResponse> {
  return apiSend('POST', '/api/approvals/suggest', { body: { source_path: sourcePath } })
}

/**
 * Unlinks a Track A auto link (201). 404 deck_not_found (details.import_path); 409 auto_link_not_found,
 * note_exists (details.path). `sync` is null without workers.
 */
export function unlinkAutoLink(request: UnlinkRequest): Promise<ApprovalSyncResult> {
  return apiSend('POST', '/api/approvals/unlink', { body: request })
}
