import { CLIENT_BAD_RESPONSE, CLIENT_NETWORK, isApiError } from '@/api/client'
import { ASK_PATH, askAssistant } from '@/api/sse'
import type { AssistantEvent } from '@/api/types'
import { applyAssistantEvent, EMPTY_ANSWER } from '@/lib/streaming'
import { envelope, hang, json, mockApi, networkError, sse, sseFrame } from '@/test/api'

const ROUTE = `POST ${ASK_PATH}`

async function caught(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise
  } catch (error) {
    return error
  }
  throw new Error('expected the promise to reject')
}

describe('askAssistant', () => {
  it('test_sse_ask_posts_with_request_header_and_reads_split_utf8_chunks', async () => {
    const stream = new TextEncoder().encode(
      sseFrame('text', { seg: 0, text: '단백질 ' }) +
        sseFrame('text', { seg: 0, text: '한국어' }) +
        sseFrame('done', {
          conversation_id: 'c1',
          turn: 1,
          stop_reason: 'end_turn',
          usage: { input_tokens: 1, output_tokens: 2, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 },
        }),
    )
    // Cut inside a three-byte Hangul character and inside the blank line.
    const cut = stream.indexOf(0xed) + 1
    const chunks = [stream.slice(0, 5), stream.slice(5, cut), stream.slice(cut, cut + 40), stream.slice(cut + 40)]
    const api = mockApi({ [ROUTE]: sse(chunks) })

    const events: AssistantEvent[] = []
    const terminal = await askAssistant({ conversation_id: null, question: 'Q?' }, { onEvent: (e) => events.push(e) })

    const request = api.last(ROUTE)
    expect(request?.headers.get('X-LSB-Request')).toBe('1')
    expect(request?.headers.get('Content-Type')).toBe('application/json')
    expect(request?.body).toEqual({ conversation_id: null, question: 'Q?' })
    expect(events.map((e) => e.type)).toEqual(['text', 'text', 'done'])
    expect(terminal).toMatchObject({ type: 'done', conversation_id: 'c1' })
    expect(events.reduce(applyAssistantEvent, EMPTY_ANSWER).segments[0]?.text).toBe('단백질 한국어')
  })

  it('test_sse_error_event_with_discard_partial_is_terminal', async () => {
    mockApi({
      [ROUTE]: sse([
        sseFrame('text', { seg: 0, text: 'draft' }),
        sseFrame('error', { code: 'refused', retryable: false, discard_partial: true, request_id: 'req_1' }),
        sseFrame('text', { seg: 0, text: 'after the end' }),
      ]),
    })
    const events: AssistantEvent[] = []
    const terminal = await askAssistant({ conversation_id: 'c', question: 'q' }, { onEvent: (e) => events.push(e) })
    expect(terminal).toMatchObject({ type: 'error', discard_partial: true })
    expect(events.map((e) => e.type)).toEqual(['text', 'error'])
    expect(events.reduce(applyAssistantEvent, EMPTY_ANSWER).segments).toEqual([])
  })

  it('test_sse_disabled_event_ends_stream', async () => {
    mockApi({ [ROUTE]: sse([sseFrame('disabled', { reason: 'no_api_key' })]) })
    await expect(askAssistant({ conversation_id: null, question: 'q' }, { onEvent: () => {} })).resolves.toEqual({
      type: 'disabled',
      reason: 'no_api_key',
    })
  })

  it('test_sse_validation_error_before_stream_becomes_api_error', async () => {
    mockApi({ [ROUTE]: envelope(422, 'validation_error', { details: { errors: [] } }) })
    const error = await caught(askAssistant({ conversation_id: null, question: '' }, { onEvent: () => {} }))
    expect(error).toMatchObject({ status: 422, code: 'validation_error' })
  })

  it('test_sse_stream_ending_without_terminal_event_is_bad_response', async () => {
    mockApi({ [ROUTE]: sse([sseFrame('text', { seg: 0, text: 'x' })]) })
    const error = await caught(askAssistant({ conversation_id: null, question: 'q' }, { onEvent: () => {} }))
    expect(isApiError(error) && error.code).toBe(CLIENT_BAD_RESPONSE)
  })

  it('test_sse_non_stream_success_is_bad_response', async () => {
    mockApi({ [ROUTE]: json({ ok: true }) })
    const error = await caught(askAssistant({ conversation_id: null, question: 'q' }, { onEvent: () => {} }))
    expect(isApiError(error) && error.code).toBe(CLIENT_BAD_RESPONSE)
  })

  it('test_sse_network_failure_is_client_network_and_not_retried', async () => {
    const api = mockApi({ [ROUTE]: networkError() })
    const error = await caught(askAssistant({ conversation_id: null, question: 'q' }, { onEvent: () => {} }))
    expect(isApiError(error) && error.code).toBe(CLIENT_NETWORK)
    expect(api.requests).toHaveLength(1)
  })

  it('test_sse_user_abort_rejects_with_abort_error', async () => {
    mockApi({ [ROUTE]: hang() })
    const controller = new AbortController()
    const pending = caught(
      askAssistant({ conversation_id: null, question: 'q' }, { onEvent: () => {} }, controller.signal),
    )
    controller.abort()
    const error = await pending
    expect(isApiError(error)).toBe(false)
    expect((error as Error).name).toBe('AbortError')
  })
})
