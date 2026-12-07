// 05 3.8 (tables.py).

import { apiGet, apiSend, segment } from '@/api/client'
import type { ItemList, Json, PresetList, PresetResult, TableQuery, TableResult, TableTypeInfo } from '@/api/types'

export function listTableTypes(signal?: AbortSignal): Promise<ItemList<TableTypeInfo>> {
  return apiGet('/api/tables/types', undefined, { signal })
}

/** Read-only POST. 422 param_invalid. */
export function queryTable(query: TableQuery, signal?: AbortSignal): Promise<TableResult> {
  return apiSend('POST', '/api/tables/query', { body: query, signal })
}

export function listPresets(signal?: AbortSignal): Promise<PresetList> {
  return apiGet('/api/tables/presets', undefined, { signal })
}

/** Read-only POST. 404 preset_not_found, 422 param_invalid (details.param), 504 query_timeout. */
export function runPreset(id: string, params: Record<string, Json> = {}, signal?: AbortSignal): Promise<PresetResult> {
  return apiSend('POST', `/api/tables/presets/${segment(id)}/run`, { body: { params }, signal })
}
