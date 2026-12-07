// 05 3.13 (git.py).

import { apiGet, apiSend, segment } from '@/api/client'
import type {
  GitStatus,
  ItemList,
  RollbackResult,
  SnapshotDiff,
  SnapshotFile,
  SnapshotInfo,
  SnapshotListParams,
} from '@/api/types'

export function getGitStatus(signal?: AbortSignal): Promise<GitStatus> {
  return apiGet('/api/git/status', undefined, { signal })
}

/** Default limit 50, at most 200. */
export function listSnapshots(params: SnapshotListParams = {}, signal?: AbortSignal): Promise<ItemList<SnapshotInfo>> {
  return apiGet('/api/git/snapshots', params, { signal })
}

/** 404 snapshot_not_found. */
export function getSnapshotFiles(sha: string, signal?: AbortSignal): Promise<ItemList<SnapshotFile>> {
  return apiGet(`/api/git/snapshots/${segment(sha)}/files`, undefined, { signal })
}

/** Unified diff, cut at 1 MiB. 404 snapshot_not_found. */
export function getSnapshotDiff(sha: string, path: string, signal?: AbortSignal): Promise<SnapshotDiff> {
  return apiGet(`/api/git/snapshots/${segment(sha)}/diff`, { path }, { signal })
}

/** Classifies without writing (`commit` is null). 409 rollback_not_applicable. */
export function previewRollback(batchId: string, signal?: AbortSignal): Promise<RollbackResult> {
  return apiGet('/api/git/rollback/preview', { batch_id: batchId }, { signal })
}

/** 409 rollback_not_applicable, 503 snapshot_failed. */
export function rollbackBatch(batchId: string): Promise<RollbackResult> {
  return apiSend('POST', '/api/git/rollback', { body: { batch_id: batchId } })
}
