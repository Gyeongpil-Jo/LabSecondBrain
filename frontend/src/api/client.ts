// HTTP client of 06 2.2. Same-origin relative URLs only; every unsafe request
// carries X-LSB-Request: 1 (05 2.2); If-Match is built from a sha256 the server
// returned (05 1.3); every non-2xx response becomes an ApiError.

/** Codes made by the client when there is no 05 1.2 envelope to read (06 2.2). */
export const CLIENT_NETWORK = 'client_network'
export const CLIENT_TIMEOUT = 'client_timeout'
export const CLIENT_BAD_RESPONSE = 'client_bad_response'
export const CLIENT_CODES = [CLIENT_NETWORK, CLIENT_TIMEOUT, CLIENT_BAD_RESPONSE] as const

export type QueryValue = string | number | boolean | null | undefined | readonly (string | number)[]
export type Query = Readonly<Record<string, QueryValue>>

export type SendMethod = 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export type GetOptions = { signal?: AbortSignal }

export type SendOptions = {
  query?: Query
  body?: unknown
  form?: FormData
  /** The sha256 the server returned for the version being changed. Sent as If-Match: "<sha256>". */
  ifMatch?: string
  signal?: AbortSignal
  timeoutMs?: number
}

const REQUEST_HEADER = 'X-LSB-Request'
const REQUEST_HEADER_VALUE = '1'
const REQUEST_ID_HEADER = 'X-Request-ID'
const JSON_TYPE = 'application/json'
const NO_CONTENT = 204
/** Status of an ApiError that never got an HTTP response. */
const NO_STATUS = 0

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details: Record<string, unknown> | null
  readonly requestId: string | null

  constructor(init: {
    status: number
    code: string
    message?: string
    details?: Record<string, unknown> | null
    requestId?: string | null
  }) {
    super(init.message ?? init.code)
    this.name = 'ApiError'
    this.status = init.status
    this.code = init.code
    this.details = init.details ?? null
    this.requestId = init.requestId ?? null
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError
}

/**
 * Builds a same-origin relative URL. Values are encoded with encodeURIComponent
 * (06 3.2), arrays are comma-joined (05 3.9), null and undefined are left out.
 */
export function buildUrl(path: string, query?: Query): string {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new TypeError(`API paths must be same-origin relative paths starting with '/': ${path}`)
  }
  if (query === undefined) return path
  const pairs: string[] = []
  for (const [name, value] of Object.entries(query)) {
    if (value === undefined || value === null) continue
    const text = Array.isArray(value) ? value.join(',') : String(value)
    pairs.push(`${encodeURIComponent(name)}=${encodeURIComponent(text)}`)
  }
  return pairs.length === 0 ? path : `${path}?${pairs.join('&')}`
}

/** Encodes one path segment (ids, shas) for a route like /api/jobs/{job_id}. */
export function segment(value: string | number): string {
  return encodeURIComponent(String(value))
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseEnvelope(body: unknown): { code: string; message: string; details: unknown; requestId: unknown } | null {
  if (!isRecord(body) || !isRecord(body.error)) return null
  const { code, message, details, request_id: requestId } = body.error
  if (typeof code !== 'string' || code === '') return null
  return { code, message: typeof message === 'string' ? message : code, details, requestId }
}

/** Turns a non-2xx response into an ApiError: the 05 1.2 envelope, or client_bad_response without one. */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  const headerId = response.headers.get(REQUEST_ID_HEADER)
  let body: unknown = null
  try {
    body = JSON.parse(await response.text())
  } catch {
    body = null
  }
  const envelope = parseEnvelope(body)
  if (envelope === null) {
    return new ApiError({
      status: response.status,
      code: CLIENT_BAD_RESPONSE,
      message: `HTTP ${response.status} without an error envelope`,
      requestId: headerId,
    })
  }
  return new ApiError({
    status: response.status,
    code: envelope.code,
    message: envelope.message,
    details: isRecord(envelope.details) ? envelope.details : null,
    requestId: typeof envelope.requestId === 'string' ? envelope.requestId : headerId,
  })
}

async function readSuccess<T>(response: Response): Promise<T> {
  if (response.status === NO_CONTENT) return undefined as T
  const raw = await response.text()
  if (raw === '') return undefined as T
  try {
    return JSON.parse(raw) as T
  } catch {
    throw new ApiError({
      status: response.status,
      code: CLIENT_BAD_RESPONSE,
      message: 'Response body is not JSON',
      requestId: response.headers.get(REQUEST_ID_HEADER),
    })
  }
}

/** True for the rejection of an aborted fetch or stream read. */
export function isAbortError(error: unknown): boolean {
  return (error instanceof Error || error instanceof DOMException) && error.name === 'AbortError'
}

/**
 * Runs one fetch with an optional timeout. A caller abort rethrows the abort
 * error untouched (TanStack Query treats it as a cancellation); the timeout
 * becomes client_timeout and any other fetch failure client_network.
 */
async function request<T>(url: string, init: RequestInit, signal?: AbortSignal, timeoutMs?: number): Promise<T> {
  const controller = new AbortController()
  let timedOut = false
  const forwardAbort = (): void => controller.abort(signal?.reason)
  if (signal?.aborted) controller.abort(signal.reason)
  signal?.addEventListener('abort', forwardAbort, { once: true })
  const timer =
    timeoutMs === undefined
      ? undefined
      : setTimeout(() => {
          timedOut = true
          controller.abort()
        }, timeoutMs)

  try {
    let response: Response
    try {
      response = await fetch(url, { ...init, signal: controller.signal })
    } catch (error) {
      if (timedOut) throw new ApiError({ status: NO_STATUS, code: CLIENT_TIMEOUT, message: `Timed out: ${url}` })
      if (signal?.aborted || isAbortError(error)) throw error
      throw new ApiError({ status: NO_STATUS, code: CLIENT_NETWORK, message: `Network error: ${url}` })
    }
    if (!response.ok) throw await errorFromResponse(response)
    return await readSuccess<T>(response)
  } finally {
    if (timer !== undefined) clearTimeout(timer)
    signal?.removeEventListener('abort', forwardAbort)
  }
}

/** GET a JSON resource. Retried once on client_network only (06 2.2). */
export async function apiGet<T>(path: string, query?: Query, opts: GetOptions = {}): Promise<T> {
  const url = buildUrl(path, query)
  const init: RequestInit = { method: 'GET', headers: { Accept: JSON_TYPE } }
  try {
    return await request<T>(url, init, opts.signal)
  } catch (error) {
    if (isApiError(error) && error.code === CLIENT_NETWORK && opts.signal?.aborted !== true) {
      return request<T>(url, init, opts.signal)
    }
    throw error
  }
}

/** A state-changing request. Never retried automatically. */
export async function apiSend<T>(method: SendMethod, path: string, opts: SendOptions = {}): Promise<T> {
  const url = buildUrl(path, opts.query)
  const headers: Record<string, string> = { Accept: JSON_TYPE, [REQUEST_HEADER]: REQUEST_HEADER_VALUE }
  if (opts.ifMatch !== undefined) headers['If-Match'] = `"${opts.ifMatch}"`
  let body: BodyInit | undefined
  if (opts.form !== undefined) {
    body = opts.form
  } else if (opts.body !== undefined) {
    headers['Content-Type'] = JSON_TYPE
    body = JSON.stringify(opts.body)
  }
  return request<T>(url, { method, headers, body }, opts.signal, opts.timeoutMs)
}

/** Headers every unsafe request carries; for callers that must use fetch directly (api/sse.ts). */
export function unsafeRequestHeaders(): Record<string, string> {
  return { [REQUEST_HEADER]: REQUEST_HEADER_VALUE }
}
