import { envelope, json, mockApi, networkError, sequence, sse, sseFrame } from '@/test/api'

describe('mockApi', () => {
  it('test_mock_api_routes_by_method_and_path_with_params', async () => {
    const api = mockApi({
      'GET /api/jobs/:id': (request) => json({ id: request.params.id }),
      'POST /api/jobs/:id': json({ posted: true }),
    })
    const response = await fetch('/api/jobs/20261206T1012%2Fx?verbose=1')
    expect(await response.json()).toEqual({ id: '20261206T1012/x' })
    expect(api.last()?.query.get('verbose')).toBe('1')
    expect(api.calls('GET /api/jobs/:id')).toHaveLength(1)
    expect(api.calls('POST /api/jobs/:id')).toHaveLength(0)
  })

  it('test_mock_api_records_json_body_and_headers', async () => {
    const api = mockApi({ 'PUT /api/x': json({}) })
    await fetch('/api/x', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'If-Match': '"abc"' },
      body: JSON.stringify({ a: 1 }),
    })
    expect(api.last()?.body).toEqual({ a: 1 })
    expect(api.last()?.headers.get('If-Match')).toBe('"abc"')
  })

  it('test_mock_api_unhandled_route_answers_404_envelope_and_is_listed', async () => {
    const api = mockApi()
    const response = await fetch('/api/nothing')
    expect(response.status).toBe(404)
    expect(await response.json()).toMatchObject({ error: { code: 'mock_unhandled_route' } })
    expect(api.unhandled).toHaveLength(1)
  })

  it('test_mock_api_reply_can_be_used_many_times_and_sequence_advances', async () => {
    mockApi({ 'GET /api/a': json({ n: 1 }), 'GET /api/b': sequence(networkError(), envelope(503, 'index_not_ready')) })
    expect(await (await fetch('/api/a')).json()).toEqual({ n: 1 })
    expect(await (await fetch('/api/a')).json()).toEqual({ n: 1 })
    await expect(fetch('/api/b')).rejects.toThrow(TypeError)
    expect((await fetch('/api/b')).status).toBe(503)
    expect((await fetch('/api/b')).status).toBe(503)
  })

  it('test_mock_api_set_replaces_routes', async () => {
    const api = mockApi({ 'GET /api/a': json(1) })
    api.set({ 'GET /api/a': json(2) })
    expect(await (await fetch('/api/a')).json()).toBe(2)
  })

  it('test_mock_api_sse_reply_streams_chunks', async () => {
    mockApi({ 'POST /api/s': sse([sseFrame('text', { seg: 0 }), 'event: done\ndata: {}\n\n']) })
    const response = await fetch('/api/s', { method: 'POST' })
    expect(response.headers.get('Content-Type')).toBe('text/event-stream')
    expect(await response.text()).toBe('event: text\ndata: {"seg":0}\n\nevent: done\ndata: {}\n\n')
  })

  it('test_mock_api_is_unstubbed_after_each_test', () => {
    expect(vi.isMockFunction(globalThis.fetch)).toBe(false)
  })
})
