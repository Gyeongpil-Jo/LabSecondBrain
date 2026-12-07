// 05 3.2 (notes.py).

import { apiGet, apiSend, segment } from '@/api/client'
import type {
  CreateNoteRequest,
  CreateNoteResult,
  ItemList,
  LineageSummary,
  LinkResolution,
  ListPage,
  NameHit,
  NameParams,
  NoteDoc,
  NoteLinks,
  NoteTree,
  NoteTreeKind,
  PendingDetail,
  PropertiesPatch,
  PropertiesPatchResult,
  RelatedSlide,
  SaveResult,
  SearchHit,
  SearchParams,
  TrashResult,
} from '@/api/types'

/** Default kinds are md and canvas. */
export function getNoteTree(kinds?: NoteTreeKind[], signal?: AbortSignal): Promise<NoteTree> {
  return apiGet('/api/notes/tree', { kinds }, { signal })
}

export function getNote(path: string, signal?: AbortSignal): Promise<NoteDoc> {
  return apiGet('/api/notes/file', { path }, { signal })
}

/** `ifMatch` is the sha256 of the version being replaced. 422 encoding; 409 write_conflict. */
export function saveNote(path: string, text: string, ifMatch: string): Promise<SaveResult> {
  return apiSend('PUT', '/api/notes/file', { query: { path }, body: { text }, ifMatch })
}

export function patchProperties(path: string, patch: PropertiesPatch, ifMatch: string): Promise<PropertiesPatchResult> {
  return apiSend('PATCH', '/api/notes/properties', { query: { path }, body: patch, ifMatch })
}

/** Exclusive create (201). 409 note_exists, name_conflict. */
export function createNote(request: CreateNoteRequest): Promise<CreateNoteResult> {
  return apiSend('POST', '/api/notes', { body: request })
}

/** Moves a .md or .canvas to .trash/. */
export function trashNote(path: string, ifMatch: string): Promise<TrashResult> {
  return apiSend('POST', '/api/notes/trash', { body: { path }, ifMatch })
}

export function searchNotes(params: SearchParams, signal?: AbortSignal): Promise<ListPage<SearchHit>> {
  return apiGet('/api/search', params, { signal })
}

export function suggestNames(params: NameParams, signal?: AbortSignal): Promise<ItemList<NameHit>> {
  return apiGet('/api/notes/names', params, { signal })
}

export function getNoteLinks(path: string, signal?: AbortSignal): Promise<NoteLinks> {
  return apiGet('/api/notes/links', { path }, { signal })
}

/** `target` is the text inside [[ ]]; `from` is the note holding the link (only for [[#heading]]). */
export function resolveLink(target: string, from?: string, signal?: AbortSignal): Promise<LinkResolution> {
  return apiGet('/api/notes/resolve', { target, from }, { signal })
}

export function getRelatedSlides(path: string, signal?: AbortSignal): Promise<ItemList<RelatedSlide>> {
  return apiGet('/api/notes/related-slides', { path }, { signal })
}

export function getLineageSummary(path: string, signal?: AbortSignal): Promise<LineageSummary> {
  return apiGet('/api/notes/lineage-summary', { path }, { signal })
}

/** 404 pending_not_found. */
export function getPending(id: string, signal?: AbortSignal): Promise<PendingDetail> {
  return apiGet(`/api/pending/${segment(id)}`, undefined, { signal })
}
