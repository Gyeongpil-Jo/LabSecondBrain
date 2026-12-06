// 05 3.12 (profiles.py).

import { apiGet, apiSend, segment } from '@/api/client'
import type {
  CloneProfileRequest,
  ItemList,
  PluginFile,
  PluginTrust,
  ProfileDetail,
  ProfileFile,
  ProfileFileInfo,
  ProfileFileSaveResult,
  ProfileInfo,
  ProfileList,
  ProfileLoadReport,
  SetActiveProfileResult,
} from '@/api/types'

const base = (id: string): string => `/api/profiles/${segment(id)}`

export function listProfiles(signal?: AbortSignal): Promise<ProfileList> {
  return apiGet('/api/profiles', undefined, { signal })
}

/** 404 profile_not_found. */
export function getProfile(id: string, signal?: AbortSignal): Promise<ProfileDetail> {
  return apiGet(base(id), undefined, { signal })
}

/** 404 profile_not_found, 422 profile_invalid, 409 plugin_trust_required (details.files). */
export function setActiveProfile(profileId: string): Promise<SetActiveProfileResult> {
  return apiSend('PUT', '/api/profiles/active', { body: { profile_id: profileId } })
}

/** 201. 409 profile_id_taken, 422 bad_id. */
export function cloneProfile(id: string, request: CloneProfileRequest): Promise<ProfileInfo> {
  return apiSend('POST', `${base(id)}/clone`, { body: request })
}

export function listProfileFiles(id: string, signal?: AbortSignal): Promise<ItemList<ProfileFileInfo>> {
  return apiGet(`${base(id)}/files`, undefined, { signal })
}

/** 403 file_not_editable, 404 path_not_found. */
export function getProfileFile(id: string, path: string, signal?: AbortSignal): Promise<ProfileFile> {
  return apiGet(`${base(id)}/file`, { path }, { signal })
}

/**
 * Saves profile.yaml or a template. Existing files need `ifMatch`; a new
 * template is sent without it. 403 profile_read_only, file_not_editable;
 * 409 file_exists, write_conflict; 422 profile_invalid (details.report).
 */
export function saveProfileFile(
  id: string,
  path: string,
  text: string,
  ifMatch?: string,
): Promise<ProfileFileSaveResult> {
  return apiSend('PUT', `${base(id)}/file`, { query: { path }, body: { text }, ifMatch })
}

/** `files` are unsaved drafts {path: text} validated instead of the files on disk. */
export function validateProfile(id: string, files?: Record<string, string>): Promise<ProfileLoadReport> {
  return apiSend('POST', `${base(id)}/validate`, { body: files === undefined ? {} : { files } })
}

export function getPluginTrust(id: string, signal?: AbortSignal): Promise<PluginTrust> {
  return apiGet(`${base(id)}/plugins`, undefined, { signal })
}

/** `files` is the list shown to the user. 409 plugin_files_changed (details.files). */
export function trustPlugins(id: string, files: PluginFile[]): Promise<PluginTrust> {
  return apiSend('POST', `${base(id)}/trust`, {
    body: { files: files.map((file) => ({ path: file.path, sha256: file.sha256 })) },
  })
}

export function reloadProfiles(): Promise<ProfileList> {
  return apiSend('POST', '/api/profiles/reload')
}
