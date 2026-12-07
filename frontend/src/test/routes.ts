// The backend's /api route list (backend/tests/data/api/routes.json, written by
// backend/tests/test_api_route_list.py). mockApi checks every mocked route and
// every request against it, and src/api/backendRoutes.test.ts checks the paths
// written in src/api/*.ts, so a frontend call to a route the backend does not
// have fails the tests instead of passing against a mock.

import { loadSharedJson } from '@/test/shared'

export type BackendRoute = { method: string; path: string }

/** Relative to backend/tests/data (see test/shared.ts). */
export const BACKEND_ROUTES_FILE = 'api/routes.json'
export const REGENERATE_ROUTES_COMMAND = 'PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list'

const API_PREFIX = '/api'
/** `{name}` or `{name:converter}`, one backend path segment. */
const BACKEND_PARAM = /^\{[^{}:]+(?::([^{}]+))?\}$/
const PATH_CONVERTER = 'path'

let cached: readonly BackendRoute[] | null = null

/** The backend route list, read once per test file. */
export function backendRoutes(): readonly BackendRoute[] {
  cached ??= loadSharedJson<BackendRoute[]>(BACKEND_ROUTES_FILE)
  return cached
}

/** True for paths the backend serves under /api; the event socket and static files are not. */
export function isApiPath(path: string): boolean {
  return path === API_PREFIX || path.startsWith(`${API_PREFIX}/`)
}

/**
 * One segment of a frontend path: a literal (still URL-encoded, as in a request
 * pathname) or a parameter (`:id` in a mock route key, `${...}` in source).
 */
export type PathSegment = { param: boolean; text: string }

/** Splits a mock route key path (`/api/jobs/:id`) into segments. */
export function patternSegments(path: string): PathSegment[] {
  return path
    .split('/')
    .slice(1)
    .map((text) => ({ param: text.startsWith(':'), text }))
}

/** Splits a concrete request pathname (`/api/jobs/42`) into literal segments. */
export function requestSegments(path: string): PathSegment[] {
  return path
    .split('/')
    .slice(1)
    .map((text) => ({ param: false, text }))
}

function matchesBackendPath(backendPath: string, segments: readonly PathSegment[]): boolean {
  const backend = backendPath.split('/').slice(1)
  for (const [i, part] of backend.entries()) {
    const param = BACKEND_PARAM.exec(part)
    if (param?.[1] === PATH_CONVERTER) {
      const rest = segments.slice(i)
      return rest.length > 0 && rest.every((segment) => segment.text !== '')
    }
    const segment = segments[i]
    if (segment === undefined) return false
    if (param !== null) {
      if (segment.text === '') return false
    } else if (segment.param || segment.text !== part) {
      return false
    }
  }
  return segments.length === backend.length
}

/**
 * The backend route with this method whose path matches. A parameter segment
 * matches only a backend parameter; a literal matches the same literal or a
 * backend parameter.
 */
export function findBackendRoute(
  method: string,
  segments: readonly PathSegment[],
  routes: readonly BackendRoute[] = backendRoutes(),
): BackendRoute | undefined {
  return routes.find((route) => route.method === method && matchesBackendPath(route.path, segments))
}

/** The failure text for a mocked route, request or source call that has no backend route. */
export function unknownRouteMessage(what: string, method: string, path: string): string {
  return (
    `${what} ${method} ${path} matches no backend route in backend/tests/data/${BACKEND_ROUTES_FILE}. ` +
    'Follow the backend (05-api.md): fix the frontend call or its mock. If the backend added the route, ' +
    `regenerate the list from the repository root: ${REGENERATE_ROUTES_COMMAND}`
  )
}
