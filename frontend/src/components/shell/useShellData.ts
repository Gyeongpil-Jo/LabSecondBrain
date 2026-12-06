// The two queries the shell reads first (06 2.4). Screens read the same cache
// through these hooks instead of calling getStatus()/getCapabilities() again.

import { queryOptions, useQuery } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { getCapabilities, getStatus } from '@/api/system'

export const statusQuery = () => queryOptions({ queryKey: keys.status(), queryFn: ({ signal }) => getStatus(signal) })

export const capabilitiesQuery = () =>
  queryOptions({
    queryKey: keys.capabilities(),
    queryFn: ({ signal }) => getCapabilities(signal),
    // Built once at server start-up (05 3.1); hello still refreshes it.
    staleTime: Number.POSITIVE_INFINITY,
  })

export function useStatus() {
  return useQuery(statusQuery())
}

export function useCapabilities() {
  return useQuery(capabilitiesQuery())
}
