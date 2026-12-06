import { QueryClient, QueryClientProvider, type QueryKey } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import {
  applyServerEvent,
  createListInvalidation,
  eventsUrl,
  LIST_BATCH_MS,
  parseServerEvent,
  reconnectDelay,
  useServerEvents,
  type ListInvalidation,
} from '@/api/events'
import { keys } from '@/api/keys'
import type { Job, ListPage, NoteDoc, Notification, ServerEvent, Status } from '@/api/types'
import { installFakeWebSocket } from '@/test/ws'

const TS = '2026-12-06T10:00:00+09:00'

function status(overrides: Partial<Status> = {}): Status {
  return {
    vault: 'initialized',
    git: 'ok',
    index: 'ready',
    audit: 'ok',
    policy: 'ok',
    watch_mode: 'auto',
    reason: null,
    active_profile: 'evidence-lab',
    claude: { enabled: true, model: 'claude-sonnet-5-5', reason: 'ok', last_error: null },
    workers: [],
    open_notifications: 0,
    ...overrides,
  }
}

function note(path: string, sha256: string): NoteDoc {
  return { path, sha256 } as NoteDoc
}

function job(overrides: Partial<Job> = {}): Job {
  return {
    id: 'j1',
    kind: 'analyze',
    key: 'm.md',
    state: 'running',
    deduplicated: false,
    created_at: TS,
    started_at: TS,
    finished_at: null,
    batch_ids: [],
    result: null,
    error: null,
    ...overrides,
  }
}

function notification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: 'n1',
    type: 'audit_ready',
    severity: 'info',
    state: 'open',
    path: null,
    params: {},
    actions: ['dismiss'],
    count: 1,
    created_at: TS,
    updated_at: TS,
    ...overrides,
  }
}

function invalidated(client: QueryClient, key: QueryKey): boolean | undefined {
  return client.getQueryState(key)?.isInvalidated
}

function seed(client: QueryClient, entries: [QueryKey, unknown][]): void {
  for (const [key, data] of entries) client.setQueryData(key, data)
}

let client: QueryClient
let lists: ListInvalidation

beforeEach(() => {
  vi.useFakeTimers()
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity, gcTime: Infinity } } })
  lists = createListInvalidation(client)
})

afterEach(() => {
  lists.cancel()
  client.clear()
  vi.useRealTimers()
})

describe('applyServerEvent', () => {
  it('test_ws_vault_changed_skips_own_write_and_invalidates_others', () => {
    seed(client, [
      [keys.noteFile('own.md'), note('own.md', 'sha-own')],
      [keys.links('own.md'), { outlinks: [], backlinks: [], truncated: false }],
      [keys.noteFile('other.md'), note('other.md', 'sha-old')],
      [keys.links('other.md'), { outlinks: [], backlinks: [], truncated: false }],
      [keys.canvasFile('board.canvas'), { path: 'board.canvas', sha256: 'c-old' }],
      [keys.noteTree(), { folders: [], items: [], truncated: false }],
      [keys.tableQuery({ type: 'sample' }), { columns: [], rows: [], total: 0, truncated: false }],
      [keys.noteFile('untouched.md'), note('untouched.md', 'u')],
    ])

    applyServerEvent(
      client,
      {
        type: 'vault.changed',
        ts: TS,
        data: {
          overflow: false,
          changes: [
            { path: 'own.md', change: 'modified', origin: 'human_edit', batch_id: 'b1', sha256: 'sha-own' },
            { path: 'other.md', change: 'modified', origin: null, batch_id: null, sha256: 'sha-new' },
            { path: 'board.canvas', change: 'modified', origin: null, batch_id: null, sha256: 'c-new' },
          ],
        },
      },
      lists,
    )

    expect(invalidated(client, keys.noteFile('own.md'))).toBe(false)
    expect(invalidated(client, keys.links('own.md'))).toBe(false)
    expect(invalidated(client, keys.noteFile('other.md'))).toBe(true)
    expect(invalidated(client, keys.links('other.md'))).toBe(true)
    expect(invalidated(client, keys.canvasFile('board.canvas'))).toBe(true)
    expect(invalidated(client, keys.noteFile('untouched.md'))).toBe(false)

    // List keys wait for the 500 ms window.
    expect(invalidated(client, keys.noteTree())).toBe(false)
    vi.advanceTimersByTime(LIST_BATCH_MS - 1)
    expect(invalidated(client, keys.tableQuery({ type: 'sample' }))).toBe(false)
    vi.advanceTimersByTime(1)
    expect(invalidated(client, keys.noteTree())).toBe(true)
    expect(invalidated(client, keys.tableQuery({ type: 'sample' }))).toBe(true)
    expect(invalidated(client, keys.noteFile('untouched.md'))).toBe(false)
  })

  it('test_ws_vault_changed_batches_list_invalidation_once_per_window', () => {
    seed(client, [[keys.noteTree(), { folders: [], items: [], truncated: false }]])
    const spy = vi.spyOn(client, 'invalidateQueries')
    const changed = (path: string): ServerEvent => ({
      type: 'vault.changed',
      ts: TS,
      data: { overflow: false, changes: [{ path, change: 'created', origin: null, batch_id: null, sha256: 'x' }] },
    })
    applyServerEvent(client, changed('a.md'), lists)
    vi.advanceTimersByTime(200)
    applyServerEvent(client, changed('b.md'), lists)
    const perPathCalls = spy.mock.calls.length
    vi.advanceTimersByTime(LIST_BATCH_MS - 200)
    expect(spy.mock.calls.length).toBe(perPathCalls + 1)
    expect(invalidated(client, keys.noteTree())).toBe(true)
    vi.advanceTimersByTime(LIST_BATCH_MS * 4)
    expect(spy.mock.calls.length).toBe(perPathCalls + 1)
  })

  it('test_ws_vault_changed_batches_links_of_other_notes', () => {
    // A change in a.md can alter the backlinks shown for b.md, so the links area joins the list window.
    seed(client, [
      [keys.links('b.md'), { outlinks: [], backlinks: [], truncated: false }],
      [keys.relatedSlides('b.md'), { items: [] }],
      [keys.noteFile('b.md'), note('b.md', 'b')],
      [keys.profiles(), {}],
    ])
    applyServerEvent(
      client,
      {
        type: 'vault.changed',
        ts: TS,
        data: {
          overflow: false,
          changes: [{ path: 'a.md', change: 'modified', origin: null, batch_id: null, sha256: 'a2' }],
        },
      },
      lists,
    )
    expect(invalidated(client, keys.links('b.md'))).toBe(false)
    vi.advanceTimersByTime(LIST_BATCH_MS - 1)
    expect(invalidated(client, keys.links('b.md'))).toBe(false)
    vi.advanceTimersByTime(1)
    expect(invalidated(client, keys.links('b.md'))).toBe(true)
    expect(invalidated(client, keys.relatedSlides('b.md'))).toBe(true)
    expect(invalidated(client, keys.noteFile('b.md'))).toBe(false)
    expect(invalidated(client, keys.profiles())).toBe(false)
  })

  it('test_ws_vault_changed_overflow_invalidates_every_vault_area_now', () => {
    seed(client, [
      [keys.noteFile('a.md'), note('a.md', 'x')],
      [keys.gitStatus(), {}],
      [keys.profiles(), {}],
    ])
    applyServerEvent(client, { type: 'vault.changed', ts: TS, data: { overflow: true, changes: [] } }, lists)
    expect(invalidated(client, keys.noteFile('a.md'))).toBe(true)
    expect(invalidated(client, keys.gitStatus())).toBe(true)
    expect(invalidated(client, keys.profiles())).toBe(false)
  })

  it('test_ws_hello_invalidates_all_queries', () => {
    seed(client, [
      [keys.status(), status({ index: 'building' })],
      [keys.capabilities(), {}],
      [keys.noteFile('a.md'), note('a.md', 'x')],
      [keys.notifications(), { items: [] }],
      [keys.profiles(), {}],
    ])
    const fresh = status({ open_notifications: 3 })

    const result = applyServerEvent(
      client,
      { type: 'hello', ts: TS, data: { status: fresh, server_version: '1.2.0' } },
      lists,
    )

    expect(result).toEqual({ kind: 'hello', serverVersion: '1.2.0' })
    expect(client.getQueryData(keys.status())).toEqual(fresh)
    expect(invalidated(client, keys.status())).toBe(false)
    for (const key of [keys.capabilities(), keys.noteFile('a.md'), keys.notifications(), keys.profiles()]) {
      expect(invalidated(client, key)).toBe(true)
    }
  })

  it('test_ws_status_changed_index_ready_invalidates_vault_areas', () => {
    seed(client, [
      [keys.status(), status({ index: 'building' })],
      [keys.noteTree(), {}],
      [keys.settings(), {}],
    ])
    applyServerEvent(client, { type: 'status.changed', ts: TS, data: { status: status() } }, lists)
    expect(client.getQueryData<Status>(keys.status())?.index).toBe('ready')
    expect(invalidated(client, keys.noteTree())).toBe(true)
    expect(invalidated(client, keys.settings())).toBe(false)
  })

  it('test_ws_status_changed_without_index_transition_only_replaces_status', () => {
    seed(client, [
      [keys.status(), status()],
      [keys.noteTree(), {}],
    ])
    applyServerEvent(client, { type: 'status.changed', ts: TS, data: { status: status({ git: 'locked' }) } }, lists)
    expect(client.getQueryData<Status>(keys.status())?.git).toBe('locked')
    expect(invalidated(client, keys.noteTree())).toBe(false)
  })

  it('test_ws_job_updated_replaces_job_in_lists_and_prepends_new_ones', () => {
    const running = job({ id: 'j1', state: 'running' })
    const other = job({ id: 'j0', state: 'succeeded', kind: 'vault_audit' })
    const page = (items: Job[]): ListPage<Job> => ({ items, total: items.length, limit: 50, offset: 0 })
    seed(client, [
      [keys.jobs(), page([running, other])],
      [keys.jobs({ state: 'running' }), page([running])],
      [keys.job('j1'), { job: running }],
    ])

    const done = job({ id: 'j1', state: 'succeeded', finished_at: TS })
    applyServerEvent(client, { type: 'job.updated', ts: TS, data: { job: done } }, lists)
    expect(client.getQueryData<ListPage<Job>>(keys.jobs())?.items.map((j) => [j.id, j.state])).toEqual([
      ['j1', 'succeeded'],
      ['j0', 'succeeded'],
    ])
    expect(client.getQueryData<ListPage<Job>>(keys.jobs({ state: 'running' }))?.items).toEqual([])
    expect(client.getQueryData<{ job: Job }>(keys.job('j1'))?.job.state).toBe('succeeded')

    const fresh = job({ id: 'j2', state: 'queued' })
    applyServerEvent(client, { type: 'job.updated', ts: TS, data: { job: fresh } }, lists)
    expect(client.getQueryData<ListPage<Job>>(keys.jobs())?.items[0]?.id).toBe('j2')
    expect(client.getQueryData<ListPage<Job>>(keys.jobs())?.total).toBe(3)
  })

  it('test_ws_job_settled_invalidates_areas_of_its_kind', () => {
    seed(client, [
      [keys.measurementsPending(), {}],
      [keys.tableTypes(), {}],
      [keys.approvals(), {}],
      [keys.auditSummary(), {}],
    ])
    const result = applyServerEvent(
      client,
      {
        type: 'job.updated',
        ts: TS,
        data: { job: job({ kind: 'analyze', state: 'failed', error: { code: 'x', message: 'x' } }) },
      },
      lists,
    )
    expect(result?.kind).toBe('job_settled')
    expect(invalidated(client, keys.measurementsPending())).toBe(true)
    expect(invalidated(client, keys.tableTypes())).toBe(true)
    expect(invalidated(client, keys.approvals())).toBe(false)

    applyServerEvent(
      client,
      { type: 'job.updated', ts: TS, data: { job: job({ id: 'j9', kind: 'track_b', state: 'running' }) } },
      lists,
    )
    expect(invalidated(client, keys.approvals())).toBe(false)
    applyServerEvent(
      client,
      { type: 'job.updated', ts: TS, data: { job: job({ id: 'j9', kind: 'track_b', state: 'succeeded' }) } },
      lists,
    )
    expect(invalidated(client, keys.approvals())).toBe(true)
    expect(invalidated(client, keys.auditSummary())).toBe(false)
  })

  it('test_ws_notification_events_insert_update_and_remove_open_items', () => {
    seed(client, [
      [keys.notifications(), { items: [notification({ id: 'n1' })] }],
      [keys.notifications({ state: 'all' }), { items: [notification({ id: 'n1' })] }],
    ])
    const n2 = notification({ id: 'n2', type: 'ppt_failed' })
    applyServerEvent(client, { type: 'notification.created', ts: TS, data: n2 }, lists)
    expect(client.getQueryData<{ items: Notification[] }>(keys.notifications())?.items.map((n) => n.id)).toEqual([
      'n2',
      'n1',
    ])

    applyServerEvent(client, { type: 'notification.updated', ts: TS, data: { ...n2, count: 4 } }, lists)
    expect(client.getQueryData<{ items: Notification[] }>(keys.notifications())?.items[0]?.count).toBe(4)

    applyServerEvent(client, { type: 'notification.closed', ts: TS, data: { id: 'n1', state: 'dismissed' } }, lists)
    expect(client.getQueryData<{ items: Notification[] }>(keys.notifications())?.items.map((n) => n.id)).toEqual(['n2'])
    const all = client.getQueryData<{ items: Notification[] }>(keys.notifications({ state: 'all' }))?.items
    expect(all?.find((n) => n.id === 'n1')?.state).toBe('dismissed')
  })

  it('test_ws_profiles_changed_invalidates_profile_dependent_areas_and_note_files', () => {
    seed(client, [
      [keys.profiles(), {}],
      [keys.templates(), {}],
      [keys.presets(), {}],
      [keys.lineageGraph(), {}],
      [keys.measurementsPending(), {}],
      [keys.auditSummary(), {}],
      [keys.status(), status()],
      [keys.noteFile('a.md'), note('a.md', 'x')],
      [keys.noteTree(), {}],
      [keys.gitStatus(), {}],
    ])
    applyServerEvent(client, { type: 'profiles.changed', ts: TS, data: { active: 'device-lineage-eln' } }, lists)
    for (const key of [
      keys.profiles(),
      keys.templates(),
      keys.presets(),
      keys.lineageGraph(),
      keys.measurementsPending(),
      keys.auditSummary(),
      keys.status(),
      keys.noteFile('a.md'),
    ]) {
      expect(invalidated(client, key)).toBe(true)
    }
    expect(invalidated(client, keys.noteTree())).toBe(false)
    expect(invalidated(client, keys.gitStatus())).toBe(false)
  })
})

describe('parseServerEvent', () => {
  it('test_parse_server_event_rejects_unknown_types_and_bad_frames', () => {
    expect(parseServerEvent('not json')).toBeNull()
    expect(parseServerEvent(JSON.stringify({ type: 'other', ts: TS, data: {} }))).toBeNull()
    expect(parseServerEvent(JSON.stringify({ type: 'hello', ts: TS }))).toBeNull()
    expect(parseServerEvent(new ArrayBuffer(2))).toBeNull()
    expect(parseServerEvent(JSON.stringify({ type: 'profiles.changed', ts: TS, data: { active: null } }))).toEqual({
      type: 'profiles.changed',
      ts: TS,
      data: { active: null },
    })
  })
})

describe('reconnectDelay', () => {
  it('test_reconnect_delay_follows_schedule_with_twenty_percent_jitter', () => {
    const middle = (): number => 0.5
    expect([0, 1, 2, 3, 4, 5, 9].map((attempt) => reconnectDelay(attempt, middle))).toEqual([
      1000, 2000, 4000, 8000, 15000, 15000, 15000,
    ])
    expect(reconnectDelay(0, () => 0)).toBe(800)
    expect(reconnectDelay(4, () => 1)).toBe(18000)
  })

  it('test_events_url_uses_page_host', () => {
    expect(eventsUrl({ protocol: 'http:', host: 'localhost:5173' })).toBe('ws://localhost:5173/ws/events')
  })
})

describe('useServerEvents', () => {
  function wrapper({ children }: { children: ReactNode }): ReactNode {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }

  const hello = (version: string): ServerEvent => ({
    type: 'hello',
    ts: TS,
    data: { status: status(), server_version: version },
  })

  it('test_ws_reconnect_backoff_resets_after_hello', () => {
    const ws = installFakeWebSocket()
    renderHook(() => useServerEvents({ random: () => 0.5 }), { wrapper })
    expect(ws.sockets).toHaveLength(1)
    expect(ws.latest().url).toBe(`ws://${window.location.host}/ws/events`)

    const dropAndWait = (ms: number): void => {
      act(() => ws.latest().serverClose())
      const before = ws.sockets.length
      act(() => vi.advanceTimersByTime(ms - 1))
      expect(ws.sockets).toHaveLength(before)
      act(() => vi.advanceTimersByTime(1))
      expect(ws.sockets).toHaveLength(before + 1)
    }

    dropAndWait(1000)
    dropAndWait(2000)
    dropAndWait(4000)

    act(() => ws.latest().open())
    dropAndWait(8000) // open alone does not reset the schedule

    act(() => ws.latest().open())
    act(() => ws.latest().receive(hello('1')))
    dropAndWait(1000)
  })

  it('test_ws_hook_reports_connection_and_long_disconnect', () => {
    const ws = installFakeWebSocket()
    const { result } = renderHook(() => useServerEvents({ random: () => 0.5 }), { wrapper })
    expect(result.current).toEqual({ connection: 'connecting', disconnectedLong: false, staleVersion: false })

    act(() => ws.latest().open())
    expect(result.current.connection).toBe('open')

    act(() => ws.latest().serverClose())
    expect(result.current.connection).toBe('closed')
    act(() => vi.advanceTimersByTime(4999))
    expect(result.current.disconnectedLong).toBe(false)
    act(() => vi.advanceTimersByTime(1))
    expect(result.current.disconnectedLong).toBe(true)
    expect(result.current.connection).toBe('connecting')

    act(() => ws.latest().open())
    expect(result.current).toMatchObject({ connection: 'open', disconnectedLong: false })
  })

  it('test_ws_hook_flags_stale_version_when_server_version_changes', () => {
    const ws = installFakeWebSocket()
    const { result } = renderHook(() => useServerEvents({ random: () => 0.5 }), { wrapper })
    act(() => ws.latest().open())
    act(() => ws.latest().receive(hello('1.0.0')))
    expect(result.current.staleVersion).toBe(false)
    act(() => ws.latest().serverClose())
    act(() => vi.advanceTimersByTime(1000))
    act(() => ws.latest().open())
    act(() => ws.latest().receive(hello('1.0.1')))
    expect(result.current.staleVersion).toBe(true)
  })

  it('test_ws_hook_applies_events_and_reports_settled_jobs', () => {
    const ws = installFakeWebSocket()
    const onJobSettled = vi.fn()
    seed(client, [[keys.noteFile('a.md'), note('a.md', 'x')]])
    renderHook(() => useServerEvents({ onJobSettled }), { wrapper })
    act(() => ws.latest().open())
    act(() => ws.latest().receive(hello('1')))
    expect(client.getQueryData(keys.status())).toEqual(status())
    expect(invalidated(client, keys.noteFile('a.md'))).toBe(true)

    const failed = job({ state: 'failed', error: { code: 'knap_timeout', message: 'x' } })
    act(() => ws.latest().receive({ type: 'job.updated', ts: TS, data: { job: failed } }))
    expect(onJobSettled).toHaveBeenCalledWith(failed)
  })

  it('test_ws_hook_closes_socket_on_unmount_without_reconnecting', () => {
    const ws = installFakeWebSocket()
    const { unmount } = renderHook(() => useServerEvents(), { wrapper })
    act(() => ws.latest().open())
    unmount()
    expect(ws.latest().closedByClient).not.toBeNull()
    act(() => vi.advanceTimersByTime(60_000))
    expect(ws.sockets).toHaveLength(1)
  })
})
