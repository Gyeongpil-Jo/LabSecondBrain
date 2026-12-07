// 05 3.14 (ppt.py).

import { apiSend } from '@/api/client'
import type { JobResponse } from '@/api/types'

/** "PPT 폴더 재스캔" (202). 503 workers_unavailable. */
export function rescanPpt(): Promise<JobResponse> {
  return apiSend('POST', '/api/ppt/rescan')
}
