import { FakeWebSocket, installFakeWebSocket } from '@/test/ws'

describe('FakeWebSocket', () => {
  it('test_fake_websocket_replaces_global_and_tracks_instances', () => {
    const ws = installFakeWebSocket()
    const socket = new WebSocket('ws://localhost/ws/events')
    expect(socket).toBeInstanceOf(FakeWebSocket)
    expect(ws.sockets).toHaveLength(1)
    expect(ws.latest().url).toBe('ws://localhost/ws/events')
  })

  it('test_fake_websocket_delivers_open_message_and_close_to_handlers_and_listeners', () => {
    const ws = installFakeWebSocket()
    const socket = new WebSocket('ws://localhost/ws/events')
    const seen: string[] = []
    socket.onopen = () => seen.push('open')
    socket.onmessage = (event) => seen.push(`message:${String(event.data)}`)
    socket.addEventListener('close', (event) => seen.push(`close:${event.code}`))
    socket.onerror = () => seen.push('error')

    ws.latest().open()
    ws.latest().receive({ type: 'hello' })
    ws.latest().receive('raw')
    ws.latest().serverClose()

    expect(seen).toEqual(['open', 'message:{"type":"hello"}', 'message:raw', 'error', 'close:1006'])
    expect(socket.readyState).toBe(FakeWebSocket.CLOSED)
  })

  it('test_fake_websocket_client_close_records_code_and_fires_close', () => {
    const ws = installFakeWebSocket()
    const socket = new WebSocket('ws://localhost/ws/events')
    const onClose = vi.fn()
    socket.onclose = onClose
    ws.latest().open()
    socket.close(1000, 'bye')
    expect(ws.latest().closedByClient).toEqual({ code: 1000, reason: 'bye' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('test_fake_websocket_receive_before_open_throws', () => {
    const ws = installFakeWebSocket()
    new WebSocket('ws://localhost/ws/events')
    expect(() => ws.latest().receive({})).toThrow(/before open/)
  })
})
