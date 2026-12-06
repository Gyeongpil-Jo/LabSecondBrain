// 05 3.1 (system.py) and GET /api/settings (3.14, settings.py).

import { apiGet, apiSend, segment } from '@/api/client'
import type {
  Capabilities,
  Job,
  JobListParams,
  JobResponse,
  ListPage,
  Settings,
  Status,
  VaultAdoption,
} from '@/api/types'

/** Container health check; always 200 while the process runs. */
export function getHealth(signal?: AbortSignal): Promise<{ status: 'ok' }> {
  return apiGet('/api/health', undefined, { signal })
}

export function getStatus(signal?: AbortSignal): Promise<Status> {
  return apiGet('/api/status', undefined, { signal })
}

export function getCapabilities(signal?: AbortSignal): Promise<Capabilities> {
  return apiGet('/api/capabilities', undefined, { signal })
}

export function getSettings(signal?: AbortSignal): Promise<Settings> {
  return apiGet('/api/settings', undefined, { signal })
}

/**
 * 409 vault_not_adoptable unless the vault is adoption_required; 409 adoption_unsafe_git_config
 * (details.keys: AdoptionUnsafeConfigDetails) when the repository's own config can run commands.
 */
export function getVaultAdoption(signal?: AbortSignal): Promise<VaultAdoption> {
  return apiGet('/api/vault/adoption', undefined, { signal })
}

/**
 * 409 vault_not_adoptable, adoption_dirty_worktree (details.paths), adoption_unsafe_git_config
 * (details.keys); 404 profile_not_found.
 */
export function postVaultAdoption(profileId: string): Promise<Status> {
  return apiSend('POST', '/api/vault/adoption', { body: { profile_id: profileId } })
}

/** Most recent first. */
export function listJobs(params: JobListParams = {}, signal?: AbortSignal): Promise<ListPage<Job>> {
  return apiGet('/api/jobs', params, { signal })
}

/** 404 job_not_found. */
export function getJob(id: string, signal?: AbortSignal): Promise<JobResponse> {
  return apiGet(`/api/jobs/${segment(id)}`, undefined, { signal })
}
