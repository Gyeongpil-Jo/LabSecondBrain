// Test helpers for components that need the query cache and a router. Not
// imported by app code, so it never reaches the bundle.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, type RenderResult } from '@testing-library/react'
import type { ReactNode } from 'react'
import { createMemoryRouter, type RouteObject } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { keys } from '@/api/keys'
import type { Capabilities, Status } from '@/api/types'
import { bindNavigation } from '@/nav'

export function statusFixture(overrides: Partial<Status> = {}): Status {
  return {
    vault: 'initialized',
    git: 'ok',
    index: 'ready',
    audit: 'ok',
    policy: 'ok',
    watch_mode: 'auto',
    reason: null,
    active_profile: 'computational-sim',
    claude: { enabled: true, model: 'claude-sonnet-5-5', reason: 'ok', last_error: null },
    workers: [],
    open_notifications: 0,
    ...overrides,
  }
}

export function capabilitiesFixture(overrides: Partial<Capabilities> = {}): Capabilities {
  return {
    version: '0.1.0',
    dev: false,
    tools: { knap: true, clip_bridge: true, ppt_render: true, reasons: {} },
    roots: {
      raw: { mounted: true, host_display: './sample_raw_data' },
      ppt_watch: { mounted: true, host_display: './sample_ppt' },
    },
    limits: {
      max_note_bytes: 10_485_760,
      max_attachment_bytes: 52_428_800,
      batch_max_rows: 1_000,
      batch_max_bytes: 5_242_880,
      question_max_chars: 4_000,
    },
    ...overrides,
  }
}

/** A client that never retries and keeps seeded data fresh, so tests decide every request. */
export function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Number.POSITIVE_INFINITY, gcTime: Number.POSITIVE_INFINITY },
      mutations: { retry: false },
    },
  })
}

/** Seeds the status and capabilities the shell would have fetched. */
export function seedShell(
  client: QueryClient,
  status: Status = statusFixture(),
  capabilities: Capabilities = capabilitiesFixture(),
): void {
  client.setQueryData(keys.status(), status)
  client.setQueryData(keys.capabilities(), capabilities)
}

export type RenderOptions = { client?: QueryClient; path?: string }
export type Rendered = RenderResult & { client: QueryClient; router: ReturnType<typeof createMemoryRouter> }

/** Renders routes in a memory router with a query client and binds nav.ts to that router. */
export function renderRoutes(
  routes: RouteObject[],
  { client = createTestQueryClient(), path = '/' }: RenderOptions = {},
) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const unbind = bindNavigation(router)
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  const unmount = result.unmount
  return Object.assign(result, {
    client,
    router,
    unmount: () => {
      unbind()
      unmount()
    },
  }) as Rendered
}

/** Renders one element inside a router (any path) and a query client. */
export function renderWithProviders(ui: ReactNode, options: RenderOptions = {}): Rendered {
  return renderRoutes([{ path: '*', element: ui }], options)
}
