import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { AssistantErrorEvent, AssistantEvent } from '@/api/types'
import { mergeBadges } from '@/components/assistant/AnswerView'
import { CitationBadge, badgeLabel } from '@/components/assistant/CitationBadge'
import { questionLength } from '@/components/assistant/QuestionForm'
import { conversationFixture, noteBadge, rawBadge, slideBadge, USAGE } from '@/components/assistant/testing'
import { canRetry } from '@/components/assistant/TurnStatus'
import { useAskStream } from '@/components/assistant/useAskStream'
import { translate, type Translate } from '@/i18n'
import { initUi } from '@/lib/store'
import { EMPTY_ANSWER } from '@/lib/streaming'
import { isStored } from '@/pages/Assistant'
import { hang, mockApi, sse, sseFrame } from '@/test/api'

const t = ((key, ...args) => translate('en', key, ...args)) as Translate

function errorEvent(code: string, retryable: boolean): AssistantErrorEvent {
  return { type: 'error', code, retryable, discard_partial: false, request_id: null }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('assistant helpers', () => {
  it('test_merge_badges_drops_repeats_across_segments_and_empty_citations', () => {
    const merged = mergeBadges([
      { text: 'a', citations: [{ cited_text: '1', badges: [noteBadge, slideBadge] }] },
      {
        text: 'b',
        citations: [
          { cited_text: '2', badges: [{ ...noteBadge, title: 'other title' }] },
          { cited_text: '3', badges: [{ ...slideBadge, slide_number: 8 }, rawBadge] },
        ],
      },
    ])
    expect(merged[0]?.citations[0]?.badges).toEqual([noteBadge, slideBadge])
    expect(merged[1]?.citations).toEqual([{ cited_text: '3', badges: [{ ...slideBadge, slide_number: 8 }, rawBadge] }])
  })

  it('test_badge_label_pads_slide_number_and_falls_back_to_name', () => {
    expect(badgeLabel(t, slideBadge)).toBe('Group meeting · Slide 07')
    expect(badgeLabel(t, { ...slideBadge, slide_number: 100 })).toBe('Group meeting · Slide 100')
    expect(badgeLabel(t, { ...noteBadge, title: '' })).toBe('@chernyaeva2023apoe')
    expect(badgeLabel(t, rawBadge)).toBe('data_path: apoe-fh/c36_clust5_4.csv')
  })

  it('test_can_retry_only_for_retryable_codes', () => {
    for (const code of ['rate_limited', 'overloaded', 'timeout', 'upstream_error', 'network', 'index_not_ready']) {
      expect(canRetry(errorEvent(code, true)), code).toBe(true)
    }
    expect(canRetry(errorEvent('rate_limited', false))).toBe(false)
    expect(canRetry(errorEvent('internal', true))).toBe(false)
    expect(canRetry(errorEvent('invalid_api_key', false))).toBe(false)
    expect(canRetry(errorEvent('conversation_not_found', false))).toBe(false)
  })

  it('test_question_length_counts_code_points', () => {
    expect(questionLength('🧪a')).toBe(2)
    expect('🧪a'.length).toBe(3)
  })

  it('test_live_turn_is_stored_once_conversation_has_its_turn', () => {
    const live = {
      id: 1,
      question: 'q',
      conversationId: null,
      failure: null,
      answer: {
        ...EMPTY_ANSWER,
        phase: 'done' as const,
        done: {
          type: 'done' as const,
          conversation_id: 'conv1',
          turn: 2,
          stop_reason: 'end_turn' as const,
          usage: USAGE,
        },
      },
    }
    expect(isStored(live, conversationFixture())).toBe(false)
    expect(isStored(live, undefined)).toBe(false)
    const withTurn = conversationFixture()
    const first = withTurn.turns[0]
    if (first === undefined) throw new Error('fixture has a turn')
    expect(isStored(live, { ...withTurn, turns: [first, { ...first, seq: 2 }] })).toBe(true)
    expect(isStored(live, { ...withTurn, id: 'other', turns: [{ ...first, seq: 2 }] })).toBe(false)
  })
})

describe('CitationBadge', () => {
  it('test_citation_badge_missing_note_is_inert_chip', async () => {
    const onOpen = vi.fn()
    const { rerender } = render(<CitationBadge badge={{ ...noteBadge, missing: true }} citedText="c" onOpen={onOpen} />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByText('· Deleted note')).toBeInTheDocument()

    rerender(<CitationBadge badge={noteBadge} citedText="cited **text**" onOpen={onOpen} />)
    const button = screen.getByRole('button', { name: 'Reduced binding of apoE4 to complement factor H' })
    expect(button).toHaveAttribute('title', 'cited **text**')
    await userEvent.click(button)
    expect(onOpen).toHaveBeenCalledWith(noteBadge)
  })
})

describe('useAskStream', () => {
  it('test_sse_text_events_are_batched_per_frame_and_terminal_flushes', async () => {
    mockApi({
      'POST /api/assistant/ask': sse([
        sseFrame('text', { seg: 0, text: 'a' }) + sseFrame('text', { seg: 0, text: 'b' }),
        sseFrame('text', { seg: 1, text: 'c' }),
        sseFrame('done', { conversation_id: 'c1', turn: 1, stop_reason: 'end_turn', usage: USAGE }),
      ]),
    })
    const terminals: AssistantEvent[] = []
    const { result } = renderHook(() => useAskStream((event) => terminals.push(event)))
    act(() => result.current.ask('q', null))
    expect(result.current.busy).toBe(true)
    await waitFor(() => expect(terminals).toHaveLength(1))
    expect(result.current.live?.answer.segments.map((segment) => segment.text)).toEqual(['ab', 'c'])
    expect(result.current.live?.answer.phase).toBe('done')
    expect(result.current.busy).toBe(false)
  })

  it('test_clear_aborts_request_and_ignores_late_events', async () => {
    const api = mockApi({ 'POST /api/assistant/ask': hang() })
    const terminals: AssistantEvent[] = []
    const { result } = renderHook(() => useAskStream((event) => terminals.push(event)))
    act(() => result.current.ask('q', 'conv1'))
    await waitFor(() => expect(api.requests).toHaveLength(1))
    act(() => result.current.clear())
    expect(api.last()?.signal?.aborted).toBe(true)
    expect(result.current.live).toBeNull()
    expect(terminals).toHaveLength(0)
  })
})
