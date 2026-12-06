// 05 3.9 (lineage.py).

import { apiGet } from '@/api/client'
import type { LineageFilter, LineageGraph, LineageTrace, LineageTraceParams } from '@/api/types'

/** `types` and `statuses` go out comma-separated. */
export function getLineageGraph(filter: LineageFilter = {}, signal?: AbortSignal): Promise<LineageGraph> {
  return apiGet('/api/lineage/graph', filter, { signal })
}

export function traceLineage(params: LineageTraceParams, signal?: AbortSignal): Promise<LineageTrace> {
  return apiGet('/api/lineage/trace', params, { signal })
}
