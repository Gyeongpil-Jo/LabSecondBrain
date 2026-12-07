// 05 3.10 (canvas.py). Trashing a canvas uses notes.trashNote.

import { apiGet, apiSend } from '@/api/client'
import type {
  CanvasDoc,
  CanvasListItem,
  CanvasSaveResult,
  CreateCanvasRequest,
  ExportLineageRequest,
  ExportLineageResult,
  ItemList,
  JsonObject,
} from '@/api/types'

export function listCanvases(signal?: AbortSignal): Promise<ItemList<CanvasListItem>> {
  return apiGet('/api/canvas', undefined, { signal })
}

/** 422 canvas_unreadable. */
export function getCanvas(path: string, signal?: AbortSignal): Promise<CanvasDoc> {
  return apiGet('/api/canvas/file', { path }, { signal })
}

/** The whole document, as read plus the screen's changes. 422 canvas_invalid (details.violations). */
export function saveCanvas(path: string, document: JsonObject, ifMatch: string): Promise<CanvasSaveResult> {
  return apiSend('PUT', '/api/canvas/file', { query: { path }, body: { document }, ifMatch })
}

/** 201. 409 note_exists, 422 canvas_invalid. */
export function createCanvas(request: CreateCanvasRequest): Promise<CanvasSaveResult> {
  return apiSend('POST', '/api/canvas', { body: request })
}

/** 201. 409 note_exists; 422 lineage_too_large, lineage_empty. */
export function exportLineageCanvas(request: ExportLineageRequest): Promise<ExportLineageResult> {
  return apiSend('POST', '/api/canvas/export-lineage', { body: request })
}
