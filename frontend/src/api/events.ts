// /ws/events client (06 2.3, 05 4): a reconnecting socket, the function that
// applies one server event to the TanStack Query cache, and useServerEvents(),
// which ties the two together for the lifetime of its caller (AppShell).

import { useQueryClient, type Query, type QueryClient, type QueryKey } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { isPathKey, isVaultKey, isVaultListKey, keyArea, keys, type Area } from '@/api/keys'
import type {
  CanvasDoc,
  Job,
  JobKind,
  JobListParams,
  JobState,
  ListPage,
  NoteDoc,
  Notification,
  NotificationClosedEvent,
  NotificationListParams,
  ServerEvent,
  ServerEventType,
  Status,
  VaultChange,
} from '@/api/types'

/** 06 2.3: 1, 2, 4, 8, 15 s, then 15 s again, each ±20 %. (검토 필요) */
export const RECONNECT_DELAYS_MS = [1_000, 2_000, 4_000, 8_000, 15_000] as const
export const RECONNECT_JITTER = 0.2
/** After this long without an open socket the shell shows "realtime disconnected". */
export const DISCONNECTED_LONG_MS = 5_000
/** List-like vault keys and the links area are invalidated once per window after vault.changed. */
export const LIST_BATCH_MS = 500
export const EVENTS_PATH = '/ws/events'

const SETTLED_STATES: ReadonlySet<JobState> = new Set(['succeeded', 'failed', 'suspended'])

/** Areas refreshed when a job of the kind finishes (06 2.3). */
const JOB_KIND_AREAS: Readonly<Record<JobKind, readonly Area[]>> = {
  analyze: ['measurements', 'tables'],
  analysis_scan: ['measurements', 'tables'],
  ppt_import: ['approvals', 'links'],
  ppt_rescan: ['approvals', 'links'],
  knowledge_sync: ['approvals', 'links'],
  track_b: ['approvals', 'links'],
  vault_audit: ['audit'],
}

/** Areas that depend on the profile set (06 2.3, profiles.changed). notes.file is added separately. */
const PROFILE_AREAS: readonly Area[] = ['profiles', 'templates', 'tables', 'lineage', 'measurements', 'audit', 'status']

const SERVER_EVENT_TYPES: ReadonlySet<ServerEventType> = new Set<ServerEventType>([
  'hello',
  'vault.changed',
  'status.changed',
  'job.updated',
  'notification.created',
  'notification.updated',
  'notification.closed',
  'profiles.changed',
])

// ---------------------------------------------------------------------------
// Parsing and URLs

export function eventsUrl(location: Pick<Location, 'protocol' | 'host'> = window.location): string {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${location.host}${EVENTS_PATH}`
}

/** Parses one text frame. Frames that are not JSON or not a known event give null. */
export function parseServerEvent(raw: unknown): ServerEvent | null {
  if (typeof raw !== 'string') return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof value !== 'object' || value === null) return null
  const { type, data } = value as { type?: unknown; data?: unknown }
  if (typeof type !== 'string' || !SERVER_EVENT_TYPES.has(type as ServerEventType)) return null
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return null
  return value as ServerEvent
}

const MAX_RECONNECT_DELAY_MS = Math.max(...RECONNECT_DELAYS_MS)

export function reconnectDelay(attempt: number, random: () => number = Math.random): number {
  const index = Math.min(Math.max(attempt, 0), RECONNECT_DELAYS_MS.length - 1)
  const base = RECONNECT_DELAYS_MS[index] ?? MAX_RECONNECT_DELAY_MS
  const jitter = (random() * 2 - 1) * RECONNECT_JITTER
  return Math.round(base * (1 + jitter))
}

// ---------------------------------------------------------------------------
// Cache updates

export interface ListInvalidation {
  /** Starts the window if none is open; the list keys are invalidated when it ends. */
  schedule(): void
  /** Ends the window now. */
  flush(): void
  cancel(): void
}

/**
 * Keys refreshed by the batched window: the list-like vault keys of 06 2.3 plus
 * every key of the links area, because a change in note A alters the backlinks
 * (and related slides) shown for note B. The changed path's own links keys are
 * also invalidated at once by the per-path rule.
 */
function isBatchedKey(queryKey: QueryKey): boolean {
  return isVaultListKey(queryKey) || keyArea(queryKey) === 'links'
}

export function createListInvalidation(client: QueryClient, delayMs: number = LIST_BATCH_MS): ListInvalidation {
  let timer: ReturnType<typeof setTimeout> | null = null
  const flush = (): void => {
    if (timer !== null) clearTimeout(timer)
    timer = null
    void client.invalidateQueries({ predicate: (query) => isBatchedKey(query.queryKey) })
  }
  return {
    schedule() {
      if (timer === null) timer = setTimeout(flush, delayMs)
    },
    flush,
    cancel() {
      if (timer !== null) clearTimeout(timer)
      timer = null
    },
  }
}

/** What the caller may want to react to beyond the cache update. */
export type AppliedEvent = { kind: 'hello'; serverVersion: string } | { kind: 'job_settled'; job: Job } | null

function invalidateAreas(client: QueryClient, areas: readonly Area[]): void {
  const set = new Set<string>(areas)
  void client.invalidateQueries({
    predicate: (query) => {
      const area = keyArea(query.queryKey)
      return area !== undefined && set.has(area)
    },
  })
}

function invalidateVault(client: QueryClient): void {
  void client.invalidateQueries({ predicate: (query) => isVaultKey(query.queryKey) })
}

/** A change whose sha256 equals the cached note or canvas is the app's own write (06 2.3). */
function isOwnWrite(client: QueryClient, change: VaultChange): boolean {
  if (change.sha256 === null) return false
  const noteSha = client.getQueryData<NoteDoc>(keys.noteFile(change.path))?.sha256
  const canvasSha = client.getQueryData<CanvasDoc>(keys.canvasFile(change.path))?.sha256
  return noteSha === change.sha256 || canvasSha === change.sha256
}

function argsOf<T>(queryKey: QueryKey): Partial<T> {
  const args = queryKey[2]
  return typeof args === 'object' && args !== null ? (args as Partial<T>) : {}
}

function updateJobList(page: ListPage<Job>, job: Job, params: Partial<JobListParams>): ListPage<Job> {
  const fits =
    (params.state === undefined || params.state === job.state) &&
    (params.kind === undefined || params.kind === job.kind)
  const index = page.items.findIndex((item) => item.id === job.id)
  if (index >= 0) {
    if (!fits) return { ...page, items: page.items.filter((item) => item.id !== job.id), total: page.total - 1 }
    const items = page.items.slice()
    items[index] = job
    return { ...page, items }
  }
  if (!fits || page.offset > 0) return page
  return { ...page, items: [job, ...page.items].slice(0, page.limit), total: page.total + 1 }
}

function applyJob(client: QueryClient, job: Job): void {
  for (const query of client.getQueryCache().findAll({ queryKey: ['jobs', 'list'] })) {
    const page = query.state.data as ListPage<Job> | undefined
    if (page === undefined) continue
    client.setQueryData(query.queryKey, updateJobList(page, job, argsOf<JobListParams>(query.queryKey)))
  }
  if (client.getQueryData(keys.job(job.id)) !== undefined) client.setQueryData(keys.job(job.id), { job })
}

type NotificationPage = { items: Notification[] }

function notificationLists(client: QueryClient): Query[] {
  return client.getQueryCache().findAll({ queryKey: ['notifications', 'list'] })
}

function listState(query: Query): NotificationListParams['state'] {
  return argsOf<NotificationListParams>(query.queryKey).state ?? 'open'
}

function upsertNotification(client: QueryClient, notification: Notification): void {
  for (const query of notificationLists(client)) {
    const page = query.state.data as NotificationPage | undefined
    if (page === undefined) continue
    const state = listState(query)
    const fits = state === 'all' || state === notification.state
    const present = page.items.some((item) => item.id === notification.id)
    let items = page.items
    if (present) {
      items = fits
        ? items.map((item) => (item.id === notification.id ? notification : item))
        : items.filter((item) => item.id !== notification.id)
    } else if (fits && argsOf<NotificationListParams>(query.queryKey).before === undefined) {
      items = [notification, ...items]
    }
    if (items !== page.items) client.setQueryData(query.queryKey, { ...page, items })
  }
}

function closeNotification(client: QueryClient, data: NotificationClosedEvent['data']): void {
  for (const query of notificationLists(client)) {
    const page = query.state.data as NotificationPage | undefined
    if (page === undefined) continue
    const state = listState(query)
    if (state === 'open') {
      client.setQueryData(query.queryKey, { ...page, items: page.items.filter((item) => item.id !== data.id) })
    } else if (state === 'all') {
      const items = page.items.map((item) => (item.id === data.id ? { ...item, state: data.state } : item))
      client.setQueryData(query.queryKey, { ...page, items })
    } else if (state === data.state) {
      void client.invalidateQueries({ queryKey: query.queryKey, exact: true })
    }
  }
}

/**
 * Applies one server event to the query cache according to the table of 06 2.3.
 *
 * vault.changed: per change that is not the app's own write, the path's
 * notes.file, links and canvas.file keys are invalidated at once. List-like
 * vault keys (tree, search, name suggestions, approvals, measurements, tables,
 * lineage, canvas list, audit, git) and the whole links area go through
 * `lists`, which batches them per 500 ms window. The links area is batched
 * too because backlinks of other notes change (an addition to the 06 2.3
 * table). Own writes skip the per-path step, so the saving screen invalidates
 * keys.links(path) itself after a successful save.
 */
export function applyServerEvent(client: QueryClient, event: ServerEvent, lists: ListInvalidation): AppliedEvent {
  switch (event.type) {
    case 'hello': {
      const statusKey = keys.status()
      client.setQueryData(statusKey, event.data.status)
      const statusHash = JSON.stringify(statusKey)
      void client.invalidateQueries({ predicate: (query) => JSON.stringify(query.queryKey) !== statusHash })
      return { kind: 'hello', serverVersion: event.data.server_version }
    }
    case 'vault.changed': {
      if (event.data.overflow) {
        invalidateVault(client)
        return null
      }
      for (const change of event.data.changes) {
        if (isOwnWrite(client, change)) continue
        void client.invalidateQueries({ predicate: (query) => isPathKey(query.queryKey, change.path) })
      }
      if (event.data.changes.length > 0) lists.schedule()
      return null
    }
    case 'status.changed': {
      const previous = client.getQueryData<Status>(keys.status())
      client.setQueryData(keys.status(), event.data.status)
      if (previous?.index === 'building' && event.data.status.index === 'ready') invalidateVault(client)
      return null
    }
    case 'job.updated': {
      const { job } = event.data
      applyJob(client, job)
      if (!SETTLED_STATES.has(job.state)) return null
      invalidateAreas(client, JOB_KIND_AREAS[job.kind] ?? [])
      return { kind: 'job_settled', job }
    }
    case 'notification.created':
    case 'notification.updated':
      upsertNotification(client, event.data)
      return null
    case 'notification.closed':
      closeNotification(client, event.data)
      return null
    case 'profiles.changed':
      invalidateAreas(client, PROFILE_AREAS)
      void client.invalidateQueries({ queryKey: ['notes', 'file'] })
      return null
  }
}

// ---------------------------------------------------------------------------
// Socket

export type ConnectionState = 'connecting' | 'open' | 'closed'

export type EventSocketOptions = {
  url: string
  onEvent: (event: ServerEvent) => void
  onState: (state: ConnectionState) => void
  random?: () => number
}

/** One /ws/events connection that reconnects on the 06 2.3 schedule; hello resets the schedule. */
export class EventSocket {
  private readonly options: EventSocketOptions
  private socket: WebSocket | null = null
  private retryTimer: ReturnType<typeof setTimeout> | null = null
  private attempt = 0
  private running = false

  constructor(options: EventSocketOptions) {
    this.options = options
  }

  start(): void {
    if (this.running) return
    this.running = true
    this.connect()
  }

  stop(): void {
    this.running = false
    if (this.retryTimer !== null) clearTimeout(this.retryTimer)
    this.retryTimer = null
    const socket = this.socket
    this.socket = null
    if (socket !== null) {
      socket.onopen = null
      socket.onmessage = null
      socket.onclose = null
      socket.onerror = null
      socket.close()
    }
  }

  private connect(): void {
    if (!this.running) return
    this.options.onState('connecting')
    let socket: WebSocket
    try {
      socket = new WebSocket(this.options.url)
    } catch {
      this.options.onState('closed')
      this.scheduleReconnect()
      return
    }
    this.socket = socket
    socket.onopen = () => this.options.onState('open')
    socket.onmessage = (message: MessageEvent) => {
      const event = parseServerEvent(message.data)
      if (event === null) return
      if (event.type === 'hello') this.attempt = 0
      this.options.onEvent(event)
    }
    socket.onclose = () => {
      if (this.socket !== socket) return
      this.socket = null
      this.options.onState('closed')
      this.scheduleReconnect()
    }
    // An error is always followed by close, which schedules the reconnect.
    socket.onerror = null
  }

  private scheduleReconnect(): void {
    if (!this.running) return
    const delay = reconnectDelay(this.attempt, this.options.random)
    this.attempt += 1
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null
      this.connect()
    }, delay)
  }
}

// ---------------------------------------------------------------------------
// Hook

export type ServerEventsState = { connection: ConnectionState; disconnectedLong: boolean; staleVersion: boolean }

export type UseServerEventsOptions = {
  /** Called once per finished job (succeeded, failed, suspended), e.g. to announce failures. */
  onJobSettled?: (job: Job) => void
  /** Jitter source; tests pass a constant. */
  random?: () => number
}

/** Opens /ws/events for the lifetime of the caller and applies its events to the QueryClient from context. */
export function useServerEvents(options: UseServerEventsOptions = {}): ServerEventsState {
  const client = useQueryClient()
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [disconnectedLong, setDisconnectedLong] = useState(false)
  const [staleVersion, setStaleVersion] = useState(false)
  const latest = useRef(options)

  useEffect(() => {
    latest.current = options
  })

  useEffect(() => {
    const lists = createListInvalidation(client)
    let firstVersion: string | null = null
    let longTimer: ReturnType<typeof setTimeout> | null = null

    const startLongTimer = (): void => {
      if (longTimer === null) longTimer = setTimeout(() => setDisconnectedLong(true), DISCONNECTED_LONG_MS)
    }
    const clearLongTimer = (): void => {
      if (longTimer !== null) clearTimeout(longTimer)
      longTimer = null
    }

    const socket = new EventSocket({
      url: eventsUrl(),
      random: (): number => (latest.current.random ?? Math.random)(),
      onState: (state) => {
        setConnection(state)
        if (state === 'open') {
          clearLongTimer()
          setDisconnectedLong(false)
        } else {
          startLongTimer()
        }
      },
      onEvent: (event) => {
        const applied = applyServerEvent(client, event, lists)
        if (applied?.kind === 'hello') {
          if (firstVersion === null) firstVersion = applied.serverVersion
          else if (firstVersion !== applied.serverVersion) setStaleVersion(true)
        } else if (applied?.kind === 'job_settled') {
          latest.current.onJobSettled?.(applied.job)
        }
      },
    })
    socket.start()

    return () => {
      socket.stop()
      lists.cancel()
      clearLongTimer()
    }
  }, [client])

  return { connection, disconnectedLong, staleVersion }
}
