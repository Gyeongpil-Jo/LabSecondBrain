import {
  askAssistant,
  deleteConversation,
  getAssistantStatus,
  getConversation,
  listConversations,
} from '@/api/assistant'
import { askAssistant as askFromSse } from '@/api/sse'
import { expectRoute, noContent, type RouteExpectation } from '@/test/api'

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'list_conversations_sends_page',
    route: 'GET /api/assistant/conversations',
    call: () => listConversations({ limit: 20 }),
    query: { limit: '20' },
  },
  {
    name: 'get_conversation_uses_id_segment',
    route: 'GET /api/assistant/conversations/:id',
    call: () => getConversation('0f3c9a1e'),
    params: { id: '0f3c9a1e' },
  },
  {
    name: 'delete_conversation_sends_delete_and_accepts_204',
    route: 'DELETE /api/assistant/conversations/:id',
    call: () => deleteConversation('0f3c9a1e'),
    reply: noContent(),
    params: { id: '0f3c9a1e' },
  },
  { name: 'get_assistant_status_calls_status', route: 'GET /api/assistant/status', call: () => getAssistantStatus() },
]

describe('assistant api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })

  it('test_assistant_module_reexports_stream_reader', () => {
    expect(askAssistant).toBe(askFromSse)
  })
})
