// 05 3.11 (assistant.py). The streaming POST /api/assistant/ask lives in
// api/sse.ts and is re-exported here.

import { apiGet, apiSend, segment } from '@/api/client'
import type { ClaudeStatus, Conversation, ConversationSummary, ListPage, PageParams } from '@/api/types'

export { askAssistant } from '@/api/sse'

export function listConversations(
  params: PageParams = {},
  signal?: AbortSignal,
): Promise<ListPage<ConversationSummary>> {
  return apiGet('/api/assistant/conversations', params, { signal })
}

/** 404 conversation_not_found. */
export function getConversation(id: string, signal?: AbortSignal): Promise<Conversation> {
  return apiGet(`/api/assistant/conversations/${segment(id)}`, undefined, { signal })
}

/** 204. 404 conversation_not_found. */
export function deleteConversation(id: string): Promise<void> {
  return apiSend('DELETE', `/api/assistant/conversations/${segment(id)}`)
}

export function getAssistantStatus(signal?: AbortSignal): Promise<ClaudeStatus> {
  return apiGet('/api/assistant/status', undefined, { signal })
}
