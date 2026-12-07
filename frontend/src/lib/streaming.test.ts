import type { AssistantEvent, Badge } from '@/api/types'
import {
  applyAssistantEvent,
  badgeKey,
  createSseParser,
  EMPTY_ANSWER,
  fenceStep,
  openFence,
  parseAssistantEvent,
  type SseMessage,
  type StreamingAnswer,
} from '@/lib/streaming'

function feed(chunks: string[]): SseMessage[] {
  const parser = createSseParser()
  const messages: SseMessage[] = []
  for (const chunk of chunks) messages.push(...parser.push(chunk))
  messages.push(...parser.end())
  return messages
}

function replay(events: AssistantEvent[]): StreamingAnswer {
  return events.reduce(applyAssistantEvent, EMPTY_ANSWER)
}

const noteBadge: Badge = { kind: 'note', path: 'a.md', name: 'a', title: 'A', note_type: null }
const slideBadge: Badge = { kind: 'slide', path: 'deck.import.md', deck: 'deck', slide_number: 7, image_path: null }

describe('createSseParser', () => {
  it('test_sse_parser_handles_split_chunks_and_discard_partial', () => {
    const stream =
      'event: text\ndata: {"seg":0,"text":"Hello "}\n\n' +
      'event: text\ndata: {"seg":0,"text":"world"}\n\n' +
      'event: error\ndata: {"code":"refused","retryable":false,"discard_partial":true,"request_id":null}\n\n'
    // Split at every position class that matters: inside a field name, inside
    // the JSON, between the two newlines that end an event.
    const chunks = [stream.slice(0, 3), stream.slice(3, 20), stream.slice(20, 47), stream.slice(47, 48)]
    chunks.push(stream.slice(48, 90), stream.slice(90))

    const messages = feed(chunks)
    expect(messages.map((m) => m.event)).toEqual(['text', 'text', 'error'])

    const events = messages.map(parseAssistantEvent)
    expect(events.every((e) => e !== null)).toBe(true)
    const partial = replay(events.slice(0, 2) as AssistantEvent[])
    expect(partial.segments[0]?.text).toBe('Hello world')

    const final = replay(events as AssistantEvent[])
    expect(final.phase).toBe('error')
    expect(final.segments).toEqual([])
    expect(final.error?.code).toBe('refused')
  })

  it('test_sse_parser_crlf_split_between_cr_and_lf_counts_as_one_line_break', () => {
    const messages = feed(['event: done\r', '\ndata: {}\r\n\r', '\n'])
    expect(messages).toEqual([{ event: 'done', data: '{}', id: null }])
  })

  it('test_sse_parser_multiline_data_comments_and_bom_handled', () => {
    const messages = feed(['﻿: keep-alive\n', 'data: a\ndata:b\nid: 7\nretry: 10\n\n'])
    expect(messages).toEqual([{ event: 'message', data: 'a\nb', id: '7' }])
  })

  it('test_sse_parser_event_without_data_is_not_dispatched', () => {
    expect(feed(['event: text\n\n'])).toEqual([])
  })

  it('test_sse_parser_unterminated_event_at_end_is_dropped', () => {
    expect(feed(['event: text\ndata: {"seg":0,"text":"x"}\n'])).toEqual([])
  })
})

describe('parseAssistantEvent', () => {
  it('test_parse_assistant_event_unknown_type_or_bad_json_returns_null', () => {
    expect(parseAssistantEvent({ event: 'message', data: '{}', id: null })).toBeNull()
    expect(parseAssistantEvent({ event: 'text', data: '{oops', id: null })).toBeNull()
    expect(parseAssistantEvent({ event: 'text', data: '[1]', id: null })).toBeNull()
  })

  it('test_parse_assistant_event_flattens_data_with_type', () => {
    expect(parseAssistantEvent({ event: 'disabled', data: '{"reason":"no_api_key"}', id: null })).toEqual({
      type: 'disabled',
      reason: 'no_api_key',
    })
  })
})

describe('applyAssistantEvent', () => {
  it('test_answer_error_without_discard_partial_keeps_text', () => {
    const state = replay([
      { type: 'text', seg: 0, text: 'partial' },
      { type: 'error', code: 'overloaded', retryable: true, discard_partial: false, request_id: 'r1' },
    ])
    expect(state.segments[0]?.text).toBe('partial')
    expect(state.phase).toBe('error')
    expect(state.error?.retryable).toBe(true)
  })

  it('test_answer_segments_created_in_seg_order_and_citations_attach_to_segment', () => {
    const state = replay([
      { type: 'text', seg: 1, text: 'second' },
      { type: 'text', seg: 0, text: 'first' },
      { type: 'citation', seg: 1, cited_text: 'quote', badges: [noteBadge] },
      { type: 'done', conversation_id: 'c', turn: 1, stop_reason: 'end_turn', usage: usage() },
    ])
    expect(state.segments.map((s) => s.text)).toEqual(['first', 'second'])
    expect(state.segments[1]?.citations).toEqual([{ cited_text: 'quote', badges: [noteBadge] }])
    expect(state.phase).toBe('done')
    expect(state.done?.conversation_id).toBe('c')
  })

  it('test_answer_duplicate_badges_merged_within_one_answer', () => {
    const state = replay([
      { type: 'text', seg: 0, text: 'a' },
      { type: 'citation', seg: 0, cited_text: 'one', badges: [noteBadge, slideBadge] },
      { type: 'text', seg: 1, text: 'b' },
      { type: 'citation', seg: 1, cited_text: 'two', badges: [{ ...noteBadge, title: 'other title' }] },
    ])
    expect(state.segments[0]?.citations[0]?.badges).toHaveLength(2)
    expect(state.segments[1]?.citations).toEqual([])
  })

  it('test_answer_disabled_event_sets_disabled_phase', () => {
    expect(replay([{ type: 'disabled', reason: 'no_api_key' }]).phase).toBe('disabled')
  })
})

describe('badgeKey', () => {
  it('test_badge_key_identity_follows_kind_specific_fields', () => {
    expect(badgeKey(noteBadge)).toBe(badgeKey({ ...noteBadge, name: 'x' }))
    expect(badgeKey(slideBadge)).not.toBe(badgeKey({ ...slideBadge, slide_number: 8 }))
    const raw: Badge = { kind: 'raw_path', path: 'a.md', field: 'raw_path', value: 'x.csv' }
    expect(badgeKey(raw)).not.toBe(badgeKey({ ...raw, field: 'data_path' }))
  })
})

describe('openFence', () => {
  it('test_open_fence_reports_language_of_unclosed_fence', () => {
    expect(openFence('text\n```mermaid\ngraph TD\nA-->B')).toEqual({ lang: 'mermaid' })
  })

  it('test_open_fence_closed_fence_returns_null', () => {
    expect(openFence('```mermaid\ngraph TD\n```\nafter')).toBeNull()
  })

  it('test_open_fence_requires_closing_fence_at_least_as_long_and_same_char', () => {
    expect(openFence('````js\ncode\n```\n')).toEqual({ lang: 'js' })
    expect(openFence('~~~\ncode\n```')).toEqual({ lang: '' })
    expect(openFence('~~~ python extra\ncode\n~~~~')).toBeNull()
  })

  it('test_open_fence_ignores_backtick_fence_with_backtick_in_info_and_deep_indent', () => {
    expect(openFence('``` a`b\ntext')).toBeNull()
    expect(openFence('    ```mermaid\ntext')).toBeNull()
  })

  it('test_fence_step_opens_keeps_and_closes_one_line_at_a_time', () => {
    const opened = fenceStep(null, '  ````text')
    expect(opened).toEqual({ char: '`', length: 4, lang: 'text' })
    expect(fenceStep(opened, '## Slide 02')).toBe(opened)
    expect(fenceStep(opened, '```')).toBe(opened)
    expect(fenceStep(opened, '    ````')).toBe(opened)
    expect(fenceStep(opened, '   ````` \t')).toBeNull()
    expect(fenceStep(null, '## Slide 02')).toBeNull()
  })
})

function usage(): {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
} {
  return { input_tokens: 1, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }
}
