// Pure helpers for streamed assistant answers (06 3.5, 04 3.3): an incremental
// text/event-stream parser, the mapping from SSE frames to AssistantEvent, a
// reducer that builds the answer from events, and the open-fence probe used to
// hold back unfinished mermaid blocks. No network, no React.

import type { AssistantDoneEvent, AssistantErrorEvent, AssistantEvent, Badge, Citation, JsonObject } from '@/api/types'

// ---------------------------------------------------------------------------
// SSE parser (WHATWG "event stream interpretation")

export type SseMessage = { event: string; data: string; id: string | null }

export interface SseParser {
  /** Feeds decoded text and returns the events completed by it. */
  push(chunk: string): SseMessage[]
  /** Ends the stream. An event without its terminating blank line is dropped, as in the spec. */
  end(): SseMessage[]
}

const DEFAULT_EVENT_TYPE = 'message'
const BYTE_ORDER_MARK = '﻿'

export function createSseParser(): SseParser {
  let buffer = ''
  let atStreamStart = true
  let eventType = ''
  let dataLines: string[] = []
  let lastEventId: string | null = null

  function processLine(line: string, out: SseMessage[]): void {
    if (line === '') {
      if (dataLines.length > 0) {
        out.push({ event: eventType || DEFAULT_EVENT_TYPE, data: dataLines.join('\n'), id: lastEventId })
      }
      eventType = ''
      dataLines = []
      return
    }
    if (line.startsWith(':')) return
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') eventType = value
    else if (field === 'data') dataLines.push(value)
    else if (field === 'id' && !value.includes('\0')) lastEventId = value
    // `retry` and unknown fields are ignored: the client never reconnects a POST stream.
  }

  function drain(final: boolean): SseMessage[] {
    const out: SseMessage[] = []
    let start = 0
    for (let i = 0; i < buffer.length; i += 1) {
      const ch = buffer[i]
      if (ch !== '\n' && ch !== '\r') continue
      if (ch === '\r' && i === buffer.length - 1 && !final) break // maybe the CR of a CRLF split across chunks
      processLine(buffer.slice(start, i), out)
      if (ch === '\r' && buffer[i + 1] === '\n') i += 1
      start = i + 1
    }
    buffer = buffer.slice(start)
    return out
  }

  return {
    push(chunk: string): SseMessage[] {
      buffer += chunk
      if (atStreamStart && buffer.length > 0) {
        if (buffer.startsWith(BYTE_ORDER_MARK)) buffer = buffer.slice(BYTE_ORDER_MARK.length)
        atStreamStart = false
      }
      return drain(false)
    },
    end(): SseMessage[] {
      const out = drain(true)
      buffer = ''
      eventType = ''
      dataLines = []
      return out
    },
  }
}

// ---------------------------------------------------------------------------
// SSE frame -> AssistantEvent

const ASSISTANT_EVENT_TYPES: ReadonlySet<string> = new Set(['text', 'citation', 'done', 'error', 'disabled'])

function isJsonObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Maps one SSE frame to an assistant event. Unknown types and malformed data give null. */
export function parseAssistantEvent(message: SseMessage): AssistantEvent | null {
  if (!ASSISTANT_EVENT_TYPES.has(message.event)) return null
  let data: unknown
  try {
    data = JSON.parse(message.data)
  } catch {
    return null
  }
  if (!isJsonObject(data)) return null
  const valid =
    message.event === 'text'
      ? typeof data.seg === 'number' && typeof data.text === 'string'
      : message.event === 'citation'
        ? typeof data.seg === 'number' && Array.isArray(data.badges)
        : message.event === 'error'
          ? typeof data.code === 'string'
          : true
  return valid ? ({ ...data, type: message.event } as unknown as AssistantEvent) : null
}

// ---------------------------------------------------------------------------
// Answer reducer

export type AnswerSegment = { text: string; citations: Citation[] }

export type StreamingAnswer = {
  segments: AnswerSegment[]
  phase: 'streaming' | 'done' | 'error' | 'disabled'
  done: AssistantDoneEvent | null
  error: AssistantErrorEvent | null
  /** badgeKey() of every badge already shown in this answer. */
  seenBadges: readonly string[]
}

export const EMPTY_ANSWER: StreamingAnswer = Object.freeze({
  segments: [],
  phase: 'streaming',
  done: null,
  error: null,
  seenBadges: [],
})

/** Identity of a badge within one answer (06 3.5): note by path, slide by path and number, raw_path by path and field. */
export function badgeKey(badge: Badge): string {
  switch (badge.kind) {
    case 'note':
      return `note\n${badge.path}`
    case 'slide':
      return `slide\n${badge.path}\n${badge.slide_number}`
    case 'raw_path':
      return `raw_path\n${badge.path}\n${badge.field}`
  }
}

function withSegment(
  segments: AnswerSegment[],
  seg: number,
  change: (s: AnswerSegment) => AnswerSegment,
): AnswerSegment[] {
  const next = segments.slice()
  for (let i = next.length; i <= seg; i += 1) next.push({ text: '', citations: [] })
  const current = next[seg] ?? { text: '', citations: [] }
  next[seg] = change(current)
  return next
}

/** Applies one assistant event to the answer. The input state is not modified. */
export function applyAssistantEvent(state: StreamingAnswer, event: AssistantEvent): StreamingAnswer {
  switch (event.type) {
    case 'text':
      return {
        ...state,
        segments: withSegment(state.segments, event.seg, (s) => ({ ...s, text: s.text + event.text })),
      }
    case 'citation': {
      const seen = new Set(state.seenBadges)
      const fresh = event.badges.filter((badge) => {
        const key = badgeKey(badge)
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
      const citation: Citation = { cited_text: event.cited_text, badges: fresh }
      return {
        ...state,
        seenBadges: [...seen],
        segments: withSegment(state.segments, event.seg, (s) =>
          fresh.length > 0 ? { ...s, citations: [...s.citations, citation] } : s,
        ),
      }
    }
    case 'done':
      return { ...state, phase: 'done', done: event }
    case 'error':
      return event.discard_partial
        ? { ...state, phase: 'error', error: event, segments: [], seenBadges: [] }
        : { ...state, phase: 'error', error: event }
    case 'disabled':
      return { ...state, phase: 'disabled' }
  }
}

// ---------------------------------------------------------------------------
// Open fence probe (06 3.5)

const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})(.*)$/
const MAX_FENCE_INDENT = 3

/** The fenced code block open before a line, or null outside any fence. */
export type OpenFence = { char: string; length: number; lang: string }

/**
 * One line of CommonMark fence tracking: the fence open after `line`, given the
 * one open before it. Fence lines themselves count as inside the block.
 * Fences inside lists and block quotes are not tracked.
 */
export function fenceStep(open: OpenFence | null, line: string): OpenFence | null {
  if (open === null) {
    const match = FENCE_OPEN.exec(line)
    const marker = match?.[1]
    if (marker === undefined) return null
    const info = (match?.[2] ?? '').trim()
    const char = marker.charAt(0)
    if (char === '`' && info.includes('`')) return null
    return { char, length: marker.length, lang: info.split(/\s+/)[0] ?? '' }
  }
  const indent = line.length - line.trimStart().length
  const rest = line.trimStart()
  if (indent > MAX_FENCE_INDENT) return open
  let run = 0
  while (rest[run] === open.char) run += 1
  return run >= open.length && rest.slice(run).trim() === '' ? null : open
}

/**
 * Returns the language of the fenced code block that is still open at the end
 * of `source` (CommonMark fence rules), or null when every fence is closed.
 */
export function openFence(source: string): { lang: string } | null {
  let open: OpenFence | null = null
  for (const line of source.split(/\r\n|\r|\n/)) open = fenceStep(open, line)
  return open === null ? null : { lang: open.lang }
}
