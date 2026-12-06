// 05 3.5 (clip.py). Both routes wait for the result and the caller can cancel
// through `signal`. 05 3.5 sets the client limit to 30 s (검토 필요), but the
// server may take 40 s: an arXiv page is two fetches of up to 20 s each (03 7.2,
// 7.4; core/safe_fetch.py). The client waits a little longer than that.

import { apiSend } from '@/api/client'
import type { ClipPreview, ClipSaveRequest, ClipSaveResult } from '@/api/types'

/** The longest the server works on one clip request: two fetches of 20 s (arXiv abstract and listing). */
export const CLIP_SERVER_MAX_MS = 40_000
/** Client timeout of both clip routes: the server's worst case plus a margin for parsing and the network. */
export const CLIP_TIMEOUT_MS = CLIP_SERVER_MAX_MS + 5_000

/** ClipError codes come back as ApiError codes (422, 502, 503, 504). */
export function previewClip(url: string, signal?: AbortSignal): Promise<ClipPreview> {
  return apiSend('POST', '/api/clip/preview', { body: { url }, signal, timeoutMs: CLIP_TIMEOUT_MS })
}

/** 201. 404 clip_expired; 409 name_conflict, generated_file_edited; 422 invalid_name, name_pattern_mismatch. */
export function saveClip(request: ClipSaveRequest, signal?: AbortSignal): Promise<ClipSaveResult> {
  return apiSend('POST', '/api/clip/save', { body: request, signal, timeoutMs: CLIP_TIMEOUT_MS })
}
