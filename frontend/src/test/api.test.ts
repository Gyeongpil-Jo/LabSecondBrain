import { envelope, json, mockApi, networkError, sequence, sse, sseFrame } from '@/test/api'

describe('mockApi', () => {
  it('test_mock_api_routes_by_method_and_path_with_params', async () => {
    const api = mockApi({
      'GET /api/jobs/:id': (request) => json({ id: request.params.id }),
      'GET /api/profiles/:id': json({ posted: true }),
    })
    const response = await fetch('/api/jobs/20261206T1012%2Fx?verbose=1')
    expect(await response.json()).toEqual({ id: '20261206T1012/x' })
    expect(api.last()?.query.get('verbose')).toBe('1')
    expect(api.calls('GET /api/jobs/:id')).toHaveLength(1)
    expect(api.calls('GET /api/profiles/:id')).toHaveLength(0)
  })

  it('test_mock_api_records_json_body_and_headers', async () => {
    const api = mockApi({ 'PUT /api/notes/file': json({}) })
    await fetch('/api/notes/file', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'If-Match': '"abc"' },
      body: JSON.stringify({ a: 1 }),
    })
    expect(api.last()?.body).toEqual({ a: 1 })
    expect(api.last()?.headers.get('If-Match')).toBe('"abc"')
  })

  it('test_mock_api_unhandled_route_answers_404_envelope_and_is_listed', async () => {
    const api = mockApi()
    const response = await fetch('/api/status')
    expect(response.status).toBe(404)
    expect(await response.json()).toMatchObject({ error: { code: 'mock_unhandled_route' } })
    expect(api.unhandled).toHaveLength(1)
  })

  it('test_mock_api_reply_can_be_used_many_times_and_sequence_advances', async () => {
    mockApi({
      'GET /api/status': json({ n: 1 }),
      'GET /api/health': sequence(networkError(), envelope(503, 'index_not_ready')),
    })
    expect(await (await fetch('/api/status')).json()).toEqual({ n: 1 })
    expect(await (await fetch('/api/status')).json()).toEqual({ n: 1 })
    await expect(fetch('/api/health')).rejects.toThrow(TypeError)
    expect((await fetch('/api/health')).status).toBe(503)
    expect((await fetch('/api/health')).status).toBe(503)
  })

  it('test_mock_api_set_replaces_routes', async () => {
    const api = mockApi({ 'GET /api/status': json(1) })
    api.set({ 'GET /api/status': json(2) })
    expect(await (await fetch('/api/status')).json()).toBe(2)
  })

  it('test_mock_api_sse_reply_streams_chunks', async () => {
    mockApi({ 'POST /api/assistant/ask': sse([sseFrame('text', { seg: 0 }), 'event: done\ndata: {}\n\n']) })
    const response = await fetch('/api/assistant/ask', { method: 'POST' })
    expect(response.headers.get('Content-Type')).toBe('text/event-stream')
    expect(await response.text()).toBe('event: text\ndata: {"seg":0}\n\nevent: done\ndata: {}\n\n')
  })

  it('test_mock_api_is_unstubbed_after_each_test', () => {
    expect(vi.isMockFunction(globalThis.fetch)).toBe(false)
  })
})

describe('mockApi backend route guard', () => {
  it('test_mocked_route_without_backend_route_throws', () => {
    expect(() => mockApi({ 'GET /api/nope': json({}) })).toThrow(
      /mocked route GET \/api\/nope matches no backend route in backend\/tests\/data\/api\/routes\.json/,
    )
    expect(() => mockApi({ 'DELETE /api/jobs/:id': json({}) })).toThrow(/DELETE \/api\/jobs\/:id/)
    expect(() => mockApi({ 'GET /api/notes/:path': json({}) })).toThrow(/matches no backend route/)
  })

  it('test_route_set_later_without_backend_route_throws', () => {
    const api = mockApi({ 'GET /api/status': json({}) })
    expect(() => api.set({ 'POST /api/status': json({}) })).toThrow(/backend\.tests\.test_api_route_list/)
  })

  // The request guard reports when the test finishes, so a test that calls an
  // unknown path must end as failed: it.fails passes exactly then.
  it.fails('test_request_to_path_not_in_route_list_fails_the_test', async () => {
    mockApi()
    await fetch('/api/nope')
  })

  it.fails('test_request_with_method_not_in_route_list_fails_the_test', async () => {
    mockApi()
    await fetch('/api/jobs/42', { method: 'DELETE' })
  })

  it('test_requests_to_backend_routes_and_non_api_paths_pass', async () => {
    const api = mockApi()
    await fetch('/api/jobs/20261206T1012%2Fx')
    await fetch('/api/attachments/slides/abc/3', { method: 'HEAD' })
    await fetch('/ws/events')
    await fetch('/assets/index-1a2b.js')
    await fetch('/favicon.svg')
    await fetch('/apis')
    expect(api.requests).toHaveLength(6)
  })
})
