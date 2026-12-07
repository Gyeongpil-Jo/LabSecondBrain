import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { Conversation } from '@/api/types'
import {
  conversationFixture,
  FakeMarkdownPreview,
  noteBadge,
  noteDocFixture,
  rawBadge,
  slideBadge,
  USAGE,
} from '@/components/assistant/testing'
import {
  capabilitiesFixture,
  createTestQueryClient,
  renderWithProviders,
  seedShell,
  statusFixture,
} from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { Component as AssistantPage } from '@/pages/Assistant'
import { json, mockApi, noContent, sse, sseFrame, type Reply, type Routes } from '@/test/api'

vi.mock('@/components/markdown/MarkdownPreview', () => ({ MarkdownPreview: FakeMarkdownPreview }))

const ASK = 'POST /api/assistant/ask'
const claudeOff = statusFixture({
  claude: { enabled: false, model: 'claude-sonnet-5-5', reason: 'no_api_key', last_error: null },
})

function done(conversationId = 'conv1', turn = 1, stopReason = 'end_turn'): string {
  return sseFrame('done', { conversation_id: conversationId, turn, stop_reason: stopReason, usage: USAGE })
}

function errorFrame(code: string, retryable: boolean, discardPartial: boolean): string {
  return sseFrame('error', { code, retryable, discard_partial: discardPartial, request_id: 'req_9' })
}

/** A stream that sends `first` and then stays open. */
function openStream(first: string): Reply {
  return {
    kind: 'response',
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
    body: () =>
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(first))
        },
      }),
  }
}

function setup({
  routes = {},
  path = '/assistant',
  status = statusFixture(),
  conversation,
}: { routes?: Routes; path?: string; status?: ReturnType<typeof statusFixture>; conversation?: Conversation } = {}) {
  const client = createTestQueryClient()
  seedShell(client, status, capabilitiesFixture())
  const summary = conversation ?? conversationFixture()
  const api = mockApi({
    'GET /api/assistant/conversations': json({
      items: [{ id: summary.id, title: summary.title, updated_at: summary.updated_at, turns: summary.turns.length }],
      total: 1,
      limit: 50,
      offset: 0,
    }),
    'GET /api/assistant/conversations/:id': json(summary),
    ...routes,
  })
  const view = renderWithProviders(<AssistantPage />, { client, path })
  return { api, client, view }
}

async function ask(text: string): Promise<void> {
  const input = screen.getByRole('textbox', { name: 'Question' })
  await userEvent.type(input, text)
  await userEvent.keyboard('{Enter}')
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Assistant page', () => {
  it('test_assistant_stream_folds_segments_merges_badges_and_opens_saved_conversation', async () => {
    const { api, view } = setup({
      routes: {
        [ASK]: sse([
          sseFrame('text', { seg: 0, text: 'RMSD is ' }),
          sseFrame('text', { seg: 0, text: '1.2 nm.' }),
          sseFrame('citation', { seg: 0, cited_text: 'RMSD rises', badges: [noteBadge, slideBadge] }),
          sseFrame('citation', { seg: 0, cited_text: 'again', badges: [noteBadge] }),
          done('conv1', 1),
        ]),
      },
    })
    await ask('What is the RMSD?')

    await waitFor(() => expect(view.router.state.location.search).toBe('?c=conv1'))
    expect(api.last(ASK)?.body).toEqual({ conversation_id: null, question: 'What is the RMSD?' })
    expect(screen.getByRole('textbox', { name: 'Question' })).toHaveValue('')
    await waitFor(() => expect(api.calls('GET /api/assistant/conversations/:id')).toHaveLength(1))
    // The stored turn replaces the live one: one question, one answer, one badge.
    const thread = screen.getByRole('log', { name: 'Conversation' })
    await waitFor(() => expect(within(thread).getAllByText('RMSD is 1.2 nm.')).toHaveLength(1))
    expect(within(thread).getAllByText('What is the RMSD?')).toHaveLength(1)
    expect(
      within(thread).getAllByRole('button', { name: 'Reduced binding of apoE4 to complement factor H' }),
    ).toHaveLength(1)
  })

  it('test_assistant_live_answer_shows_badges_once_with_cited_text_tooltip', async () => {
    setup({
      routes: {
        [ASK]: openStream(
          sseFrame('text', { seg: 0, text: 'Partial' }) +
            sseFrame('citation', { seg: 0, cited_text: 'RMSD rises', badges: [noteBadge, slideBadge] }) +
            sseFrame('citation', { seg: 0, cited_text: 'again', badges: [noteBadge] }),
        ),
      },
    })
    await ask('Q')
    const sources = await screen.findByRole('group', { name: 'Sources' })
    const badges = within(sources).getAllByRole('button')
    expect(badges.map((badge) => badge.textContent)).toEqual([
      'Reduced binding of apoE4 to complement factor H',
      'Group meeting · Slide 07',
    ])
    expect(badges[0]).toHaveAttribute('title', 'RMSD rises')
    expect(screen.getByTestId('preview-model')).toHaveAttribute('data-streaming', 'true')
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
  })

  it('test_assistant_discard_partial_error_removes_partial_answer', async () => {
    setup({
      routes: {
        [ASK]: sse([sseFrame('text', { seg: 0, text: 'Partial draft' }), errorFrame('refused', false, true)]),
      },
    })
    await ask('Q')
    expect(await screen.findByText('The model did not answer this request.')).toBeInTheDocument()
    expect(screen.queryByText('Partial draft')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    expect(screen.getByText('Request ID: req_9')).toBeInTheDocument()
  })

  it('test_assistant_retryable_error_keeps_partial_and_retry_resends_question', async () => {
    const { api } = setup({
      routes: {
        [ASK]: sse([sseFrame('text', { seg: 0, text: 'Partial draft' }), errorFrame('rate_limited', true, false)]),
      },
    })
    await ask('Why?')
    expect(await screen.findByText('Too many requests. Try again shortly.')).toBeInTheDocument()
    expect(screen.getByText('Partial draft')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(api.calls(ASK)).toHaveLength(2))
    expect(api.last(ASK)?.body).toEqual({ conversation_id: null, question: 'Why?' })
  })

  it('test_assistant_non_retryable_error_offers_no_retry', async () => {
    setup({ routes: { [ASK]: sse([errorFrame('invalid_api_key', false, false)]) } })
    await ask('Q')
    expect(await screen.findByText(/The API key was rejected/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('test_assistant_conversation_busy_offers_new_conversation_with_question', async () => {
    const { view } = setup({
      path: '/assistant?c=conv1',
      routes: { [ASK]: sse([errorFrame('conversation_busy', false, false)]) },
    })
    await screen.findByText('RMSD is 1.2 nm.')
    await ask('Follow-up')
    await userEvent.click(await screen.findByRole('button', { name: 'Start a new conversation' }))
    expect(view.router.state.location.search).toBe('')
    expect(screen.getByRole('textbox', { name: 'Question' })).toHaveValue('Follow-up')
  })

  it('test_assistant_conversation_not_found_offers_new_conversation', async () => {
    // core/assistant.py sends conversation_not_found when the conversation was deleted meanwhile.
    setup({
      path: '/assistant?c=conv1',
      routes: { [ASK]: sse([errorFrame('conversation_not_found', false, true)]) },
    })
    await screen.findByText('RMSD is 1.2 nm.')
    await ask('Follow-up')
    expect(await screen.findByText('This conversation no longer exists. Start a new conversation.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start a new conversation' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('test_assistant_index_not_ready_is_retryable', async () => {
    setup({ routes: { [ASK]: sse([errorFrame('index_not_ready', true, true)]) } })
    await ask('Q')
    expect(await screen.findByText('The search index is still being built. Try again shortly.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('test_assistant_max_tokens_marks_answer_truncated', async () => {
    setup({
      routes: {
        [ASK]: sse([sseFrame('text', { seg: 0, text: 'Long' }), done('conv2', 1, 'max_tokens')]),
        'GET /api/assistant/conversations/:id': json(conversationFixture({ id: 'conv2', turns: [] })),
      },
    })
    await ask('Q')
    expect(await screen.findByText('The answer was cut off at the length limit.')).toBeInTheDocument()
  })

  it('test_assistant_stop_aborts_request_and_drops_partial_answer', async () => {
    const { api } = setup({
      path: '/assistant?c=conv1',
      routes: { [ASK]: openStream(sseFrame('text', { seg: 0, text: 'Half an answer' })) },
    })
    await screen.findByText('RMSD is 1.2 nm.')
    await ask('Follow-up')
    expect(await screen.findByText('Half an answer')).toBeInTheDocument()
    expect(api.last(ASK)?.body).toEqual({ conversation_id: 'conv1', question: 'Follow-up' })

    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(api.last(ASK)?.signal?.aborted).toBe(true)
    expect(screen.queryByText('Half an answer')).not.toBeInTheDocument()
    await waitFor(() => expect(api.calls('GET /api/assistant/conversations/:id')).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Ask' })).toBeInTheDocument()
  })

  it('test_assistant_claude_disabled_disables_input_and_keeps_conversations_readable', async () => {
    setup({ status: claudeOff, path: '/assistant?c=conv1' })
    const input = screen.getByRole('textbox', { name: 'Question' })
    expect(input).toBeDisabled()
    expect(input).toHaveAccessibleDescription(/ANTHROPIC_API_KEY.*Saved conversations stay readable/)
    expect(await screen.findByText('RMSD is 1.2 nm.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New conversation' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Reduced binding of apoE4 to complement factor H' })).toBeEnabled()
  })

  it('test_assistant_disabled_event_shows_disabled_state_and_refreshes_status', async () => {
    const { api } = setup({ routes: { [ASK]: sse([sseFrame('disabled', { reason: 'no_api_key' })]) } })
    api.set({ 'GET /api/status': json(claudeOff) })
    await ask('Q')
    expect(await screen.findByRole('alert')).toHaveTextContent(/no API key/)
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Question' })).toBeDisabled())
  })

  it('test_assistant_stale_conversation_is_read_only_and_continues_in_new_one', async () => {
    const { view } = setup({ path: '/assistant?c=conv1', conversation: conversationFixture({ stale: true }) })
    expect(await screen.findByText('RMSD is 1.2 nm.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Question' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Continue in a new conversation' }))
    expect(view.router.state.location.search).toBe('')
    expect(screen.getByRole('textbox', { name: 'Question' })).toBeEnabled()
  })

  it('test_assistant_input_counts_code_points_and_shift_enter_adds_line', async () => {
    const { api, client } = setup()
    client.setQueryData(
      keys.capabilities(),
      capabilitiesFixture({ limits: { ...capabilitiesFixture().limits, question_max_chars: 5 } }),
    )
    const input = screen.getByRole('textbox', { name: 'Question' })
    await userEvent.type(input, '🧪a')
    expect(screen.getByText('3 characters left')).toBeInTheDocument()
    await userEvent.type(input, '{Shift>}{Enter}{/Shift}bcd')
    expect(input).toHaveValue('🧪a\nbcd')
    expect(screen.getByText('1 characters over the limit')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    await userEvent.keyboard('{Enter}')
    expect(api.calls(ASK)).toHaveLength(0)
  })

  it('test_assistant_delete_conversation_asks_for_confirmation', async () => {
    const { api, view } = setup({
      path: '/assistant?c=conv1',
      routes: { 'DELETE /api/assistant/conversations/:id': noContent() },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Delete “What is the RMSD?”' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete this conversation?' })
    expect(api.calls('DELETE /api/assistant/conversations/:id')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(api.calls('DELETE /api/assistant/conversations/:id')).toHaveLength(1))
    expect(api.last('DELETE /api/assistant/conversations/:id')?.params.id).toBe('conv1')
    await waitFor(() => expect(view.router.state.location.search).toBe(''))
  })

  it('test_assistant_slide_badge_opens_drawer_with_slide_section', async () => {
    const importNote = [
      '# Deck',
      '',
      '## Slide 01',
      'first',
      '',
      '## Slide 07',
      '',
      '```text',
      'RMSD rises to 1.2 nm.',
      '```',
      '',
      '## Slide 08',
      'eighth',
    ].join('\n')
    setup({
      path: '/assistant?c=conv1',
      conversation: conversationFixture({
        turns: [
          {
            seq: 1,
            question: 'Q',
            display: { segments: [{ text: 'A', citations: [{ cited_text: 'RMSD rises', badges: [slideBadge] }] }] },
            stop_reason: 'end_turn',
            created_at: '2026-12-06T10:00:00+09:00',
          },
        ],
      }),
      routes: { 'GET /api/notes/file': json(noteDocFixture(slideBadge.path, importNote)) },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Group meeting · Slide 07' }))
    const drawer = await screen.findByRole('dialog', { name: 'Cited slide' })
    expect(await within(drawer).findByTestId('slide-section')).toHaveTextContent(
      /^## Slide 07\s+```text\s+RMSD rises to 1\.2 nm\.\s+```$/,
    )
    expect(within(drawer).getByRole('img')).toHaveAttribute(
      'src',
      `/api/attachments/file?path=${encodeURIComponent(slideBadge.image_path ?? '')}`,
    )
    expect(within(drawer).getByRole('button', { name: 'Open import note' })).toBeInTheDocument()
  })

  it('test_assistant_note_badge_opens_drawer_with_note_preview_and_missing_badge_is_inert', async () => {
    setup({
      path: '/assistant?c=conv1',
      conversation: conversationFixture({
        turns: [
          {
            seq: 1,
            question: 'Q',
            display: {
              segments: [
                {
                  text: 'A',
                  citations: [
                    { cited_text: 'c1', badges: [noteBadge] },
                    { cited_text: 'c2', badges: [{ ...noteBadge, path: 'gone.md', name: 'gone', missing: true }] },
                    { cited_text: 'c3', badges: [rawBadge] },
                  ],
                },
              ],
            },
            stop_reason: 'end_turn',
            created_at: '2026-12-06T10:00:00+09:00',
          },
        ],
      }),
      routes: { 'GET /api/notes/file': json(noteDocFixture(noteBadge.path, '# Paper\nBody text')) },
    })
    expect(await screen.findByText('· Deleted note')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /gone/ })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Reduced binding of apoE4 to complement factor H' }))
    const drawer = await screen.findByRole('dialog', { name: 'Cited note' })
    expect(await within(drawer).findByTestId('preview-note')).toHaveTextContent('Body text')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Close' }))

    await userEvent.click(screen.getByRole('button', { name: 'data_path: apoe-fh/c36_clust5_4.csv' }))
    const rawDrawer = await screen.findByRole('dialog', { name: 'Raw data path' })
    expect(within(rawDrawer).getByText('./sample_raw_data/apoe-fh/c36_clust5_4.csv')).toBeInTheDocument()
  })

  it('test_assistant_answer_links_resolved_after_done_open_note_drawer', async () => {
    const { api } = setup({
      routes: {
        [ASK]: sse([sseFrame('text', { seg: 0, text: 'See [[Foo]] and [[Missing]].' }), done('conv3', 1)]),
        'GET /api/assistant/conversations/:id': json(conversationFixture({ id: 'conv3', turns: [] })),
        'GET /api/notes/resolve': (request) =>
          json(
            request.query.get('target') === 'Foo'
              ? { path: '10_Notes/Foo.md', ambiguous: false }
              : { path: null, ambiguous: false },
          ),
        'GET /api/notes/file': json(noteDocFixture('10_Notes/Foo.md', 'Foo body')),
      },
    })
    await ask('Q')
    await userEvent.click(await screen.findByRole('button', { name: 'link:Foo' }))
    expect(screen.queryByRole('button', { name: 'link:Missing' })).not.toBeInTheDocument()
    expect(api.calls('GET /api/notes/resolve').map((request) => request.query.get('from'))).toEqual([null, null])
    const drawer = await screen.findByRole('dialog', { name: 'Cited note' })
    expect(await within(drawer).findByTestId('preview-note')).toHaveTextContent('Foo body')
  })
})
