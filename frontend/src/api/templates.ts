// 05 3.4 (templates.py): templates, forms, renders and batch import.

import { apiGet, apiSend } from '@/api/client'
import type {
  BatchCommitResult,
  BatchFormat,
  BatchPreview,
  FormRef,
  FormSchema,
  LinkOptions,
  LinkOptionsRequest,
  RenderPreview,
  RenderRequest,
  RenderResult,
  TemplatesInfo,
  TemplateValidation,
} from '@/api/types'

export function getTemplates(signal?: AbortSignal): Promise<TemplatesInfo> {
  return apiGet('/api/templates', undefined, { signal })
}

/** 404 form_not_found. */
export function getForm(form: FormRef, signal?: AbortSignal): Promise<FormSchema> {
  return apiGet('/api/templates/form', { kind: form.kind, id: form.id }, { signal })
}

/** Read-only POST: call again whenever another form value changes. */
export function getLinkOptions(request: LinkOptionsRequest, signal?: AbortSignal): Promise<LinkOptions> {
  return apiSend('POST', '/api/templates/link-options', { body: request, signal })
}

/** Renders without writing. */
export function previewRender(request: RenderRequest, signal?: AbortSignal): Promise<RenderPreview> {
  return apiSend('POST', '/api/templates/preview', { body: request, signal })
}

/** Creates (201) or, for a `patch` action, patches `request.target` with If-Match. 409 name_conflict, sequence_exhausted. */
export function renderTemplate(request: RenderRequest, ifMatch?: string): Promise<RenderResult> {
  return apiSend('POST', '/api/templates/render', { body: request, ifMatch })
}

export type BatchPreviewRequest = {
  file: Blob
  /** File name sent with the upload; its extension sets the default format. */
  fileName?: string
  entity?: string
  format?: BatchFormat
  /** {source column: field key | null}; sent as a JSON string. */
  columnMap?: Record<string, string | null>
}

/**
 * Multipart upload. 413 size_limit (`SizeLimitDetails`: bytes, rows or columns); 422 entity_not_importable,
 * duplicate_column, too_many_render_errors.
 */
export function previewBatch(request: BatchPreviewRequest, signal?: AbortSignal): Promise<BatchPreview> {
  const form = new FormData()
  if (request.fileName === undefined) form.append('file', request.file)
  else form.append('file', request.file, request.fileName)
  if (request.entity !== undefined) form.append('entity', request.entity)
  if (request.format !== undefined) form.append('format', request.format)
  if (request.columnMap !== undefined) form.append('column_map', JSON.stringify(request.columnMap))
  return apiSend('POST', '/api/templates/batch/preview', { form, signal })
}

/**
 * `jobId` is BatchPreview.job_id. A preview commits once: a second commit is 404 import_expired.
 * 409 batch_partially_committed (`BatchPartiallyCommittedDetails`) when it stopped after writing some
 * notes; 422 batch_has_errors.
 */
export function commitBatch(jobId: string, skipInvalid: boolean): Promise<BatchCommitResult> {
  return apiSend('POST', '/api/templates/batch', { body: { job_id: jobId, skip_invalid: skipInvalid } })
}

/** knap validate on unsaved template text. 503 knap_unavailable, 504 knap_timeout. */
export function validateTemplate(text: string, signal?: AbortSignal): Promise<TemplateValidation> {
  return apiSend('POST', '/api/templates/validate', { body: { text }, signal })
}
