// FakeWebSocket: replaces the global WebSocket through vi.stubGlobal (06 10.1).
// Everything is synchronous: a test pushes server frames with receive(), opens
// with open() and drops the connection with serverClose(). Wrap those calls in
// act() when a React component listens. setup.ts unstubs after each test.
//
//   const ws = installFakeWebSocket()
//   render(<Shell />)
//   act(() => ws.latest().open())
//   act(() => ws.latest().receive({ type: 'hello', ts: '…', data: { status, server_version: '1' } }))

import { vi } from 'vitest'

type Listener = (event: Event) => void

const CONNECTING = 0
const OPEN = 1
const CLOSING = 2
const CLOSED = 3
const ABNORMAL_CLOSURE = 1006
const NORMAL_CLOSURE = 1000

export class FakeWebSocket {
  static readonly CONNECTING = CONNECTING
  static readonly OPEN = OPEN
  static readonly CLOSING = CLOSING
  static readonly CLOSED = CLOSED
  /** Every socket constructed since the last installFakeWebSocket(), oldest first. */
  static instances: FakeWebSocket[] = []

  readonly CONNECTING = CONNECTING
  readonly OPEN = OPEN
  readonly CLOSING = CLOSING
  readonly CLOSED = CLOSED

  readonly url: string
  readonly protocol = ''
  readonly extensions = ''
  binaryType: BinaryType = 'blob'
  bufferedAmount = 0
  readyState: number = CONNECTING

  onopen: Listener | null = null
  onmessage: Listener | null = null
  onclose: Listener | null = null
  onerror: Listener | null = null

  /** Frames the client sent. */
  readonly sent: unknown[] = []
  /** Set when the client called close(). */
  closedByClient: { code: number; reason: string } | null = null

  private readonly listeners = new Map<string, Set<Listener>>()

  constructor(url: string | URL) {
    this.url = String(url)
    FakeWebSocket.instances.push(this)
  }

  // --- WebSocket API used by the app -------------------------------------

  send(data: unknown): void {
    if (this.readyState !== OPEN) throw new DOMException('WebSocket is not open', 'InvalidStateError')
    this.sent.push(data)
  }

  close(code: number = NORMAL_CLOSURE, reason = ''): void {
    if (this.readyState === CLOSED || this.readyState === CLOSING) return
    this.closedByClient = { code, reason }
    this.finishClose(code, reason, true)
  }

  addEventListener(type: string, listener: Listener): void {
    const set = this.listeners.get(type) ?? new Set<Listener>()
    set.add(listener)
    this.listeners.set(type, set)
  }

  removeEventListener(type: string, listener: Listener): void {
    this.listeners.get(type)?.delete(listener)
  }

  // --- Test controls -----------------------------------------------------

  /** Completes the handshake. */
  open(): void {
    if (this.readyState !== CONNECTING) throw new Error(`FakeWebSocket.open() in readyState ${this.readyState}`)
    this.readyState = OPEN
    this.emit('open', new Event('open'))
  }

  /** Delivers one server frame. Objects are sent as JSON text, strings as they are. */
  receive(frame: unknown): void {
    if (this.readyState !== OPEN) throw new Error('FakeWebSocket.receive() before open()')
    const data = typeof frame === 'string' ? frame : JSON.stringify(frame)
    this.emit('message', Object.assign(new Event('message'), { data }))
  }

  /** The server or the network ends the connection (default 1006, as after a failed handshake). */
  serverClose(code = ABNORMAL_CLOSURE, reason = ''): void {
    if (this.readyState === CLOSED) return
    if (code === ABNORMAL_CLOSURE) this.emit('error', new Event('error'))
    this.finishClose(code, reason, code !== ABNORMAL_CLOSURE)
  }

  private finishClose(code: number, reason: string, wasClean: boolean): void {
    this.readyState = CLOSED
    this.emit('close', Object.assign(new Event('close'), { code, reason, wasClean }))
  }

  private emit(type: 'open' | 'message' | 'close' | 'error', event: Event): void {
    const handler = { open: this.onopen, message: this.onmessage, close: this.onclose, error: this.onerror }[type]
    handler?.call(this, event)
    for (const listener of this.listeners.get(type) ?? []) listener.call(this, event)
  }
}

export type FakeSocketServer = {
  /** Every socket constructed since installation, oldest first. */
  readonly sockets: readonly FakeWebSocket[]
  /** The most recent socket; throws when none was opened. */
  latest(): FakeWebSocket
}

/** Stubs the global WebSocket with FakeWebSocket and resets the instance list. */
export function installFakeWebSocket(): FakeSocketServer {
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
  return {
    get sockets() {
      return FakeWebSocket.instances
    },
    latest() {
      const socket = FakeWebSocket.instances[FakeWebSocket.instances.length - 1]
      if (socket === undefined) throw new Error('No FakeWebSocket has been constructed')
      return socket
    },
  }
}
