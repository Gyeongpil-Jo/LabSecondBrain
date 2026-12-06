// mockApi(routes): replaces fetch through vi.stubGlobal for one test (06 10.1).
// src/test/setup.ts calls vi.unstubAllGlobals() after each test, so the real
// global comes back without a manual restore.
//
// Backend route guard (test/routes.ts): a mocked /api route key that matches no
// route of backend/tests/data/api/routes.json throws at once, and a request to an
// /api path with no backend route fails the test when it finishes. Other paths
// (/ws/events, /assets/..., root files) are not checked.
//
//   const api = mockApi({
//     'GET /api/status': json(status),
//     'PUT /api/notes/file': (req) => (req.headers.get('If-Match') ? json(saved) : envelope(428, 'precondition_required')),
//     'GET /api/jobs/:id': (req) => json({ job: jobs[req.params.id] }),
//   })
//   ...
//   expect(api.calls('PUT /api/notes/file')[0]?.body).toEqual({ text: 'x' })

import { expect, onTestFinished, vi, type Mock } from 'vitest'
import { findBackendRoute, isApiPath, patternSegments, requestSegments, unknownRouteMessage } from '@/test/routes'

/** A response description. A fresh Response is built for every call, so a route can answer more than once. */
export type Reply =
  | { kind: 'response'; status: number; headers: Record<string, string>; body: () => BodyInit | null }
  | { kind: 'network_error' }
  | { kind: 'hang' }

export type RecordedRequest = {
  method: string
  /** The URL exactly as the code passed it to fetch. */
  url: string
  /** Pathname without the query string. */
  path: string
  query: URLSearchParams
  /** Values of `:name` segments of the matched route. */
  params: Record<string, string>
  headers: Headers
  /** Parsed JSON for JSON bodies, the FormData for multipart, the string otherwise, undefined without a body. */
  body: unknown
  signal: AbortSignal | null
}

export type RouteHandler = (request: RecordedRequest) => Reply | Promise<Reply>
export type Routes = Record<string, Reply | RouteHandler>

export type MockApi = {
  /** Every request in order, matched or not. */
  readonly requests: RecordedRequest[]
  /** Requests that matched no route; they were answered with a 404 envelope. */
  readonly unhandled: RecordedRequest[]
  /** Requests that matched the route key, e.g. 'GET /api/jobs/:id'. */
  calls(route: string): RecordedRequest[]
  /** The last request, optionally of one route. */
  last(route?: string): RecordedRequest | undefined
  /** Adds or replaces routes after creation. */
  set(routes: Routes): void
  readonly fetch: Mock<typeof fetch>
}

const JSON_TYPE = 'application/json'
const UNHANDLED_STATUS = 404
const MOCK_REQUEST_ID = '0000000000000000'

// ---------------------------------------------------------------------------
// Reply helpers

export function json(body: unknown, init: { status?: number; headers?: Record<string, string> } = {}): Reply {
  const text = JSON.stringify(body)
  return {
    kind: 'response',
    status: init.status ?? 200,
    headers: { 'Content-Type': JSON_TYPE, ...init.headers },
    body: () => text,
  }
}

/** The 05 1.2 error envelope. */
export function envelope(
  status: number,
  code: string,
  opts: { details?: Record<string, unknown> | null; message?: string; requestId?: string } = {},
): Reply {
  const requestId = opts.requestId ?? MOCK_REQUEST_ID
  return json(
    { error: { code, message: opts.message ?? code, details: opts.details ?? null, request_id: requestId } },
    { status, headers: { 'X-Request-ID': requestId } },
  )
}

export function noContent(): Reply {
  return { kind: 'response', status: 204, headers: {}, body: () => null }
}

export function text(body: string, status = 200, contentType = 'text/plain'): Reply {
  return { kind: 'response', status, headers: { 'Content-Type': contentType }, body: () => body }
}

/** A text/event-stream body delivered as the given chunks (strings are UTF-8 encoded). */
export function sse(chunks: (string | Uint8Array)[], status = 200): Reply {
  return {
    kind: 'response',
    status,
    headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
    body: () => byteStream(chunks),
  }
}

/** One SSE frame in the 04 3.3 format. */
export function sseFrame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** fetch rejects with a TypeError, as on a refused connection. */
export function networkError(): Reply {
  return { kind: 'network_error' }
}

/** fetch never settles until the request's signal aborts. */
export function hang(): Reply {
  return { kind: 'hang' }
}

/** Answers with the replies in order; the last one repeats. */
export function sequence(...replies: Reply[]): RouteHandler {
  let index = 0
  return () => {
    const reply = replies[Math.min(index, replies.length - 1)]
    index += 1
    if (reply === undefined) throw new Error('sequence() needs at least one reply')
    return reply
  }
}

function byteStream(chunks: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  const queue = chunks.map((chunk) => (typeof chunk === 'string' ? encoder.encode(chunk) : chunk))
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      const next = queue.shift()
      if (next === undefined) controller.close()
      else controller.enqueue(next)
    },
  })
}

// ---------------------------------------------------------------------------
// Routing

type CompiledRoute = { key: string; method: string; pattern: RegExp; names: string[]; reply: Reply | RouteHandler }

function compileRoute(key: string, reply: Reply | RouteHandler): CompiledRoute {
  const match = /^([A-Z]+) (\/\S*)$/.exec(key)
  if (match?.[1] === undefined || match[2] === undefined) {
    throw new Error(`mockApi: route key must look like 'GET /api/path', got '${key}'`)
  }
  if (isApiPath(match[2]) && findBackendRoute(match[1], patternSegments(match[2])) === undefined) {
    throw new Error(`mockApi: ${unknownRouteMessage('mocked route', match[1], match[2])}`)
  }
  const names: string[] = []
  const source = match[2]
    .split('/')
    .map((segment) => {
      if (segment.startsWith(':')) {
        names.push(segment.slice(1))
        return '([^/]+)'
      }
      return segment.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    })
    .join('/')
  return { key, method: match[1], pattern: new RegExp(`^${source}$`), names, reply }
}

function matchRoute(
  routes: CompiledRoute[],
  method: string,
  path: string,
): { route: CompiledRoute; params: Record<string, string> } | null {
  for (const route of routes) {
    if (route.method !== method) continue
    const found = route.pattern.exec(path)
    if (found === null) continue
    const params: Record<string, string> = {}
    route.names.forEach((name, i) => {
      params[name] = decodeURIComponent(found[i + 1] ?? '')
    })
    return { route, params }
  }
  return null
}

function recordBody(body: BodyInit | null | undefined, headers: Headers): unknown {
  if (body === undefined || body === null) return undefined
  if (typeof FormData !== 'undefined' && body instanceof FormData) return body
  if (typeof body === 'string') {
    if (headers.get('Content-Type')?.startsWith(JSON_TYPE)) {
      try {
        return JSON.parse(body)
      } catch {
        return body
      }
    }
    return body
  }
  return body
}

function abortError(signal: AbortSignal): unknown {
  return signal.reason ?? new DOMException('The operation was aborted.', 'AbortError')
}

async function respond(reply: Reply, signal: AbortSignal | null): Promise<Response> {
  if (reply.kind === 'network_error') throw new TypeError('Failed to fetch')
  if (reply.kind === 'hang') {
    return new Promise<Response>((_resolve, reject) => {
      if (signal === null) return
      if (signal.aborted) reject(abortError(signal))
      signal.addEventListener('abort', () => reject(abortError(signal)), { once: true })
    })
  }
  return new Response(reply.body(), { status: reply.status, headers: reply.headers })
}

export function mockApi(initial: Routes = {}): MockApi {
  let routes = Object.entries(initial).map(([key, reply]) => compileRoute(key, reply))
  const requests: RecordedRequest[] = []
  const unhandled: RecordedRequest[] = []
  const byRoute = new Map<RecordedRequest, string>()
  const offContract: RecordedRequest[] = []
  onTestFinished(() => {
    if (offContract.length === 0) return
    const lines = new Set(offContract.map((request) => unknownRouteMessage('request', request.method, request.path)))
    throw new Error(`mockApi: ${[...lines].join('\nmockApi: ')}`)
  })

  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    const parsed = new URL(url, 'http://localhost')
    const method = (init?.method ?? 'GET').toUpperCase()
    const headers = new Headers(init?.headers)
    const signal = init?.signal ?? null
    const found = matchRoute(routes, method, parsed.pathname)
    const request: RecordedRequest = {
      method,
      url,
      path: parsed.pathname,
      query: parsed.searchParams,
      params: found?.params ?? {},
      headers,
      body: recordBody(init?.body, headers),
      signal,
    }
    requests.push(request)
    if (isApiPath(request.path) && findBackendRoute(method, requestSegments(request.path)) === undefined) {
      offContract.push(request)
    }
    if (signal?.aborted) throw abortError(signal)
    if (found === null) {
      unhandled.push(request)
      return respond(envelope(UNHANDLED_STATUS, 'mock_unhandled_route', { message: `${method} ${url}` }), signal)
    }
    byRoute.set(request, found.route.key)
    const reply = typeof found.route.reply === 'function' ? await found.route.reply(request) : found.route.reply
    return respond(reply, signal)
  })

  vi.stubGlobal('fetch', fetchMock)

  return {
    requests,
    unhandled,
    calls: (route) => requests.filter((request) => byRoute.get(request) === route),
    last: (route) => {
      const list = route === undefined ? requests : requests.filter((request) => byRoute.get(request) === route)
      return list[list.length - 1]
    },
    set: (more) => {
      const replaced = new Set(Object.keys(more))
      routes = [
        ...Object.entries(more).map(([key, reply]) => compileRoute(key, reply)),
        ...routes.filter((route) => !replaced.has(route.key)),
      ]
    },
    fetch: fetchMock,
  }
}

// ---------------------------------------------------------------------------
// Route assertions for the router modules

export type RouteExpectation = {
  /** Route key as in mockApi, e.g. 'GET /api/jobs/:id'. */
  route: string
  call: () => Promise<unknown>
  reply?: Reply
  /** Exact query string parameters (decoded). Defaults to none. */
  query?: Record<string, string>
  /** Values of the route's `:name` segments (decoded). */
  params?: Record<string, string>
  /** Exact JSON body; undefined means no body. A FormData body is checked by the caller. */
  body?: unknown
  /** Expected If-Match sha256 (sent quoted); undefined means no If-Match header. */
  ifMatch?: string
}

/**
 * Runs `call` against a mock that answers `route`, then checks that exactly that
 * route was hit once with the given query, body and If-Match, and that unsafe
 * methods carried X-LSB-Request: 1 while GET did not. Returns the request.
 */
export async function expectRoute(expected: RouteExpectation): Promise<RecordedRequest> {
  const api = mockApi({ [expected.route]: expected.reply ?? json({}) })
  await expected.call()
  if (api.unhandled.length > 0) {
    throw new Error(`unexpected request ${api.unhandled[0]?.method} ${api.unhandled[0]?.url}`)
  }
  const calls = api.calls(expected.route)
  if (calls.length !== 1) throw new Error(`expected one call of ${expected.route}, got ${calls.length}`)
  const request = calls[0] as RecordedRequest
  expect(Object.fromEntries(request.query)).toEqual(expected.query ?? {})
  if (expected.params !== undefined) expect(request.params).toEqual(expected.params)
  if (!(request.body instanceof FormData)) expect(request.body).toEqual(expected.body)
  expect(request.headers.get('If-Match')).toBe(expected.ifMatch === undefined ? null : `"${expected.ifMatch}"`)
  expect(request.headers.get('X-LSB-Request')).toBe(request.method === 'GET' ? null : '1')
  return request
}
