// 05 3.5 (clip.py). Both routes wait for the result; the client gives up after
// 30 s (05 3.5, 검토 필요) and the caller can cancel through `signal`.

import { apiSend } from '@/api/client'
import type { ClipPreview, ClipSaveRequest, ClipSaveResult } from '@/api/types'

export const CLIP_TIMEOUT_MS = 30_000

/** ClipError codes come back as ApiError codes (422, 502, 503, 504). */
export function previewClip(url: string, signal?: AbortSignal): Promise<ClipPreview> {
  return apiSend('POST', '/api/clip/preview', { body: { url }, signal, timeoutMs: CLIP_TIMEOUT_MS })
}

/** 201. 404 clip_expired; 409 name_conflict, generated_file_edited; 422 invalid_name, name_pattern_mismatch. */
export function saveClip(request: ClipSaveRequest, signal?: AbortSignal): Promise<ClipSaveResult> {
  return apiSend('POST', '/api/clip/save', { body: request, signal, timeoutMs: CLIP_TIMEOUT_MS })
}
