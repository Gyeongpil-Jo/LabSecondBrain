import {
  ApiError,
  apiGet,
  apiSend,
  buildUrl,
  CLIENT_BAD_RESPONSE,
  CLIENT_NETWORK,
  CLIENT_TIMEOUT,
  isApiError,
} from '@/api/client'
import { envelope, hang, json, mockApi, networkError, noContent, sequence, text } from '@/test/api'

const SHA = 'a'.repeat(64)

async function caught(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise
  } catch (error) {
    return error
  }
  throw new Error('expected the promise to reject')
}

describe('apiSend', () => {
  it('test_api_send_adds_request_header_and_if_match', async () => {
    const api = mockApi({ 'PUT /api/notes/file': json({ sha256: 'b'.repeat(64) }) })

    const result = await apiSend<{ sha256: string }>('PUT', '/api/notes/file', {
      query: { path: '10_Samples/S 1#a.md' },
      body: { text: 'hello' },
      ifMatch: SHA,
    })

    expect(result.sha256).toBe('b'.repeat(64))
    const request = api.last('PUT /api/notes/file')
    expect(request?.headers.get('X-LSB-Request')).toBe('1')
    expect(request?.headers.get('If-Match')).toBe(`"${SHA}"`)
    expect(request?.headers.get('Content-Type')).toBe('application/json')
    expect(request?.query.get('path')).toBe('10_Samples/S 1#a.md')
    expect(request?.body).toEqual({ text: 'hello' })
    expect(request?.url.startsWith('/api/')).toBe(true)
  })

  it('test_api_send_without_body_or_if_match_still_sends_request_header', async () => {
    const api = mockApi({ 'POST /api/audit/run': json({ job: { id: 'j' } }, { status: 202 }) })
    await apiSend('POST', '/api/audit/run')
    const request = api.last()
    expect(request?.headers.get('X-LSB-Request')).toBe('1')
    expect(request?.headers.has('If-Match')).toBe(false)
    expect(request?.headers.has('Content-Type')).toBe(false)
    expect(request?.body).toBeUndefined()
  })

  it('test_api_send_form_data_leaves_content_type_to_browser', async () => {
    const api = mockApi({ 'POST /api/templates/batch/preview': json({}) })
    const form = new FormData()
    form.append('entity', 'sample')
    await apiSend('POST', '/api/templates/batch/preview', { form })
    const request = api.last()
    expect(request?.headers.get('X-LSB-Request')).toBe('1')
    expect(request?.headers.has('Content-Type')).toBe(false)
    expect(request?.body).toBe(form)
  })

  it('test_api_send_no_content_resolves_undefined', async () => {
    mockApi({ 'DELETE /api/assistant/conversations/c1': noContent() })
    await expect(apiSend('DELETE', '/api/assistant/conversations/c1')).resolves.toBeUndefined()
  })

  it('test_api_send_network_error_is_not_retried', async () => {
    const api = mockApi({ 'POST /api/ppt/rescan': networkError() })
    const error = await caught(apiSend('POST', '/api/ppt/rescan'))
    expect(isApiError(error) && error.code).toBe(CLIENT_NETWORK)
    expect(api.requests).toHaveLength(1)
  })

  it('test_api_send_timeout_becomes_client_timeout', async () => {
    vi.useFakeTimers()
    try {
      mockApi({ 'POST /api/clip/preview': hang() })
      const pending = caught(apiSend('POST', '/api/clip/preview', { body: { url: 'https://x' }, timeoutMs: 30_000 }))
      await vi.advanceTimersByTimeAsync(30_000)
      const error = await pending
      expect(isApiError(error) && error.code).toBe(CLIENT_TIMEOUT)
    } finally {
      vi.useRealTimers()
    }
  })

  it('test_api_send_rejects_absolute_urls', async () => {
    mockApi()
    await expect(apiSend('POST', 'http://evil.example/api/x')).rejects.toThrow(/relative/)
    await expect(apiGet('//evil.example/api/x')).rejects.toThrow(/relative/)
  })
})

describe('apiGet', () => {
  it('test_api_error_envelope_becomes_api_error_with_code', async () => {
    mockApi({
      'POST /api/notes': envelope(409, 'note_exists', {
        details: { path: '10_Samples/S-261006-01.md' },
        requestId: '0f3c9a1e5b7d4c22',
        message: 'A note with this name already exists.',
      }),
    })

    const error = await caught(apiSend('POST', '/api/notes', { body: { path: '10_Samples/S-261006-01.md' } }))

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 409,
      code: 'note_exists',
      details: { path: '10_Samples/S-261006-01.md' },
      requestId: '0f3c9a1e5b7d4c22',
    })
  })

  it('test_api_get_non_envelope_error_becomes_client_bad_response', async () => {
    mockApi({ 'GET /api/status': text('<html>bad gateway</html>', 502, 'text/html') })
    const error = await caught(apiGet('/api/status'))
    expect(error).toMatchObject({ status: 502, code: CLIENT_BAD_RESPONSE })
  })

  it('test_api_get_invalid_json_success_becomes_client_bad_response', async () => {
    mockApi({ 'GET /api/status': text('{not json', 200, 'application/json') })
    const error = await caught(apiGet('/api/status'))
    expect(error).toMatchObject({ status: 200, code: CLIENT_BAD_RESPONSE })
  })

  it('test_api_get_retries_once_on_network_error', async () => {
    const api = mockApi({ 'GET /api/status': sequence(networkError(), json({ vault: 'initialized' })) })
    await expect(apiGet('/api/status')).resolves.toEqual({ vault: 'initialized' })
    expect(api.requests).toHaveLength(2)
  })

  it('test_api_get_second_network_error_fails_with_client_network', async () => {
    const api = mockApi({ 'GET /api/status': networkError() })
    const error = await caught(apiGet('/api/status'))
    expect(error).toMatchObject({ code: CLIENT_NETWORK, status: 0 })
    expect(api.requests).toHaveLength(2)
  })

  it('test_api_get_http_errors_are_not_retried', async () => {
    const api = mockApi({ 'GET /api/notes/tree': envelope(503, 'index_not_ready') })
    const error = await caught(apiGet('/api/notes/tree'))
    expect(error).toMatchObject({ code: 'index_not_ready', status: 503 })
    expect(api.requests).toHaveLength(1)
  })

  it('test_api_get_sends_no_request_header_and_serialises_query', async () => {
    const api = mockApi({ 'GET /api/lineage/graph': json({}) })
    await apiGet('/api/lineage/graph', { types: ['sample', 'device'], q: undefined, include_ppt: false, depth: 3 })
    const request = api.last()
    expect(request?.headers.has('X-LSB-Request')).toBe(false)
    expect(request?.query.get('types')).toBe('sample,device')
    expect(request?.query.has('q')).toBe(false)
    expect(request?.query.get('include_ppt')).toBe('false')
    expect(request?.query.get('depth')).toBe('3')
  })

  it('test_api_get_caller_abort_rejects_with_abort_and_no_retry', async () => {
    const api = mockApi({ 'GET /api/search': hang() })
    const controller = new AbortController()
    const pending = caught(apiGet('/api/search', { q: 'x' }, { signal: controller.signal }))
    controller.abort()
    const error = await pending
    expect(isApiError(error)).toBe(false)
    expect((error as Error).name).toBe('AbortError')
    expect(api.requests).toHaveLength(1)
  })
})

describe('buildUrl', () => {
  it('test_build_url_encodes_values_and_skips_null', () => {
    expect(buildUrl('/api/notes/file', { path: '가 b/#c&d.md', x: null })).toBe(
      '/api/notes/file?path=%EA%B0%80%20b%2F%23c%26d.md',
    )
    expect(buildUrl('/api/status')).toBe('/api/status')
  })
})
