// 05 3.7 (measurements.py). Every route also answers 503 workers_unavailable (no analyzer)
// and 409 no_active_profile.

import { apiGet, apiSend } from '@/api/client'
import type {
  JobResponse,
  ListPage,
  MeasurementResult,
  MeasurementRunResult,
  PageParams,
  PendingMeasurement,
  Waiver,
} from '@/api/types'

export function listPendingMeasurements(
  params: PageParams = {},
  signal?: AbortSignal,
): Promise<ListPage<PendingMeasurement>> {
  return apiGet('/api/measurements/pending', params, { signal })
}

/** 1–100 paths (202). Notes that fail the manual-run check come back in `rejected`. */
export function runMeasurements(paths: string[]): Promise<MeasurementRunResult> {
  return apiSend('POST', '/api/measurements/run', { body: { paths } })
}

/** 202. 409 confirmation_required (details.conditions); 422 not_analyzable, no_plugin, plugin_untrusted, raw_*. */
export function reanalyzeMeasurement(path: string, waive: Waiver[] = []): Promise<JobResponse> {
  return apiSend('POST', '/api/measurements/reanalyze', { body: { path, waive } })
}

/** 404 path_not_found; 422 not_analyzable (the note is not a measurement of the analysis entity). */
export function getMeasurementResult(path: string, signal?: AbortSignal): Promise<MeasurementResult> {
  return apiGet('/api/measurements/result', { path }, { signal })
}
