// The question in flight (06 3.5): events from api/sse.ts are queued and
// folded into the answer once per animation frame; the terminal event is
// applied at once. Stopping aborts the request and drops the partial answer.

import { useCallback, useEffect, useRef, useState } from 'react'
import { isAbortError } from '@/api/client'
import { askAssistant } from '@/api/sse'
import type { AssistantEvent } from '@/api/types'
import { applyAssistantEvent, EMPTY_ANSWER, type StreamingAnswer } from '@/lib/streaming'

export type LiveTurn = {
  /** Increases with every question; late events of an older request are ignored. */
  id: number
  question: string
  conversationId: string | null
  answer: StreamingAnswer
  /** An error thrown instead of a terminal event (422 before the stream, broken connection). */
  failure: unknown
}

export type AskStream = {
  live: LiveTurn | null
  /** True while the answer is still arriving. */
  busy: boolean
  ask: (question: string, conversationId: string | null) => void
  /** Aborts the request (if any) and removes the live turn. */
  clear: () => void
}

const TERMINAL: ReadonlySet<AssistantEvent['type']> = new Set(['done', 'error', 'disabled'])
const FALLBACK_FRAME_MS = 16

type FrameHandle = { cancel: () => void }

function nextFrame(callback: () => void): FrameHandle {
  if (typeof requestAnimationFrame === 'function') {
    const id = requestAnimationFrame(callback)
    return { cancel: () => cancelAnimationFrame(id) }
  }
  const id = setTimeout(callback, FALLBACK_FRAME_MS)
  return { cancel: () => clearTimeout(id) }
}

export function useAskStream(onTerminal: (event: AssistantEvent) => void): AskStream {
  const [live, setLive] = useState<LiveTurn | null>(null)
  const controller = useRef<AbortController | null>(null)
  const queue = useRef<AssistantEvent[]>([])
  const frame = useRef<FrameHandle | null>(null)
  const sequence = useRef(0)
  const terminalHandler = useRef(onTerminal)

  useEffect(() => {
    terminalHandler.current = onTerminal
  })

  const cancelFrame = useCallback((): void => {
    frame.current?.cancel()
    frame.current = null
  }, [])

  const flush = useCallback(
    (id: number): void => {
      cancelFrame()
      const events = queue.current
      queue.current = []
      if (events.length === 0) return
      setLive((turn) =>
        turn === null || turn.id !== id ? turn : { ...turn, answer: events.reduce(applyAssistantEvent, turn.answer) },
      )
    },
    [cancelFrame],
  )

  const clear = useCallback((): void => {
    controller.current?.abort()
    controller.current = null
    cancelFrame()
    queue.current = []
    setLive(null)
  }, [cancelFrame])

  const ask = useCallback(
    (question: string, conversationId: string | null): void => {
      controller.current?.abort()
      cancelFrame()
      queue.current = []
      sequence.current += 1
      const id = sequence.current
      const request = new AbortController()
      controller.current = request
      setLive({ id, question, conversationId, answer: EMPTY_ANSWER, failure: null })

      const onEvent = (event: AssistantEvent): void => {
        if (request.signal.aborted) return
        queue.current.push(event)
        if (TERMINAL.has(event.type)) flush(id)
        else if (frame.current === null) frame.current = nextFrame(() => flush(id))
      }

      askAssistant({ conversation_id: conversationId, question }, { onEvent }, request.signal).then(
        (terminal) => {
          if (request.signal.aborted) return
          controller.current = null
          flush(id)
          terminalHandler.current(terminal)
        },
        (error: unknown) => {
          if (request.signal.aborted || isAbortError(error)) return
          controller.current = null
          flush(id)
          setLive((turn) =>
            turn === null || turn.id !== id
              ? turn
              : { ...turn, failure: error, answer: { ...turn.answer, phase: 'error' } },
          )
        },
      )
    },
    [cancelFrame, flush],
  )

  useEffect(
    () => () => {
      controller.current?.abort()
      frame.current?.cancel()
    },
    [],
  )

  const busy = live !== null && live.answer.phase === 'streaming' && live.failure === null
  return { live, busy, ask, clear }
}
