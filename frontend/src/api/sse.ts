// Assistant stream reader (06 3.5, 04 3.3). EventSource cannot POST or send
// X-LSB-Request, so the stream is read with fetch and a ReadableStream reader;
// lib/streaming.ts parses the frames.

import {
  ApiError,
  CLIENT_BAD_RESPONSE,
  CLIENT_NETWORK,
  errorFromResponse,
  isAbortError,
  unsafeRequestHeaders,
} from '@/api/client'
import type { AskRequest, AssistantEvent } from '@/api/types'
import { createSseParser, parseAssistantEvent, type SseMessage } from '@/lib/streaming'

export const ASK_PATH = '/api/assistant/ask'

const EVENT_STREAM_TYPE = 'text/event-stream'
const TERMINAL_TYPES: ReadonlySet<AssistantEvent['type']> = new Set(['done', 'error', 'disabled'])
const NO_STATUS = 0

export type AskHandlers = {
  /** Every event in stream order, the terminal one (done, error, disabled) last. */
  onEvent: (event: AssistantEvent) => void
}

/**
 * POSTs a question and delivers the 04 3.3 events as they arrive. Resolves with
 * the terminal event. Rejects with an ApiError for an HTTP error before the
 * stream (422 validation), client_network for a broken connection and
 * client_bad_response for a stream that is not one or ends without a terminal
 * event. Aborting `signal` rejects with the AbortError itself; nothing is retried.
 */
export async function askAssistant(
  body: AskRequest,
  handlers: AskHandlers,
  signal?: AbortSignal,
): Promise<AssistantEvent> {
  let response: Response
  try {
    response = await fetch(ASK_PATH, {
      method: 'POST',
      headers: { ...unsafeRequestHeaders(), 'Content-Type': 'application/json', Accept: EVENT_STREAM_TYPE },
      body: JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if (signal?.aborted || isAbortError(error)) throw error
    throw new ApiError({ status: NO_STATUS, code: CLIENT_NETWORK, message: `Network error: ${ASK_PATH}` })
  }
  if (!response.ok) throw await errorFromResponse(response)
  const contentType = response.headers.get('Content-Type') ?? ''
  if (!contentType.startsWith(EVENT_STREAM_TYPE) || response.body === null) {
    throw new ApiError({ status: response.status, code: CLIENT_BAD_RESPONSE, message: 'Not an event stream' })
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parser = createSseParser()
  let terminal: AssistantEvent | null = null

  const deliver = (messages: SseMessage[]): void => {
    for (const message of messages) {
      if (terminal !== null) return
      const event = parseAssistantEvent(message)
      if (event === null) continue
      handlers.onEvent(event)
      if (TERMINAL_TYPES.has(event.type)) terminal = event
    }
  }

  try {
    while (terminal === null) {
      const { done, value } = await reader.read()
      if (done) {
        deliver(parser.push(decoder.decode()))
        deliver(parser.end())
        break
      }
      deliver(parser.push(decoder.decode(value, { stream: true })))
    }
  } catch (error) {
    if (signal?.aborted || isAbortError(error)) throw error
    throw new ApiError({ status: response.status, code: CLIENT_NETWORK, message: 'Stream interrupted' })
  } finally {
    // The server closes after the terminal event; stop reading either way.
    reader.cancel().catch(() => undefined)
  }

  if (terminal === null) {
    throw new ApiError({
      status: response.status,
      code: CLIENT_BAD_RESPONSE,
      message: 'Stream ended without a terminal event',
    })
  }
  return terminal
}
