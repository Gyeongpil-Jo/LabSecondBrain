// Assistant (06 6.7): saved conversations on the left, the thread and the
// question input in the middle, cited sources in a drawer on the right. Without
// an API key only the input is off; saved conversations stay readable (06 2.4).

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { MessagesSquare } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { getConversation } from '@/api/assistant'
import { keys } from '@/api/keys'
import type { AssistantEvent, Badge, Conversation } from '@/api/types'
import { ChatThread, type ThreadTurn } from '@/components/assistant/ChatThread'
import { CitationDrawer } from '@/components/assistant/CitationDrawer'
import { ConversationList } from '@/components/assistant/ConversationList'
import { DEFAULT_QUESTION_MAX_CHARS, QuestionForm } from '@/components/assistant/QuestionForm'
import { LiveTurnStatus, TruncatedNote } from '@/components/assistant/TurnStatus'
import { useAskStream, type LiveTurn } from '@/components/assistant/useAskStream'
import { buttonClass, toneClass } from '@/components/common/styles'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { useCapabilities } from '@/components/shell/useShellData'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'

/** The live turn is replaced by the stored one once the refetched conversation contains it. */
export function isStored(live: LiveTurn, conversation: Conversation | undefined): boolean {
  const done = live.answer.done
  if (done === null || conversation === undefined || conversation.id !== done.conversation_id) return false
  return conversation.turns.some((turn) => turn.seq === done.turn)
}

export function Component() {
  const t = useT()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const maxChars = useCapabilities().data?.limits.question_max_chars ?? DEFAULT_QUESTION_MAX_CHARS
  const [params, setParams] = useSearchParams()
  const conversationId = params.get('c')
  const [question, setQuestion] = useState('')
  const [drawer, setDrawer] = useState<Badge | null>(null)

  const conversation = useQuery({
    queryKey: keys.conversation(conversationId ?? ''),
    queryFn: ({ signal }) => getConversation(conversationId ?? '', signal),
    enabled: conversationId !== null,
  })

  const selectConversation = (id: string | null): void => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (id === null) next.delete('c')
        else next.set('c', id)
        return next
      },
      { replace: id === null },
    )
  }

  const onTerminal = (event: AssistantEvent): void => {
    if (event.type === 'done') {
      void client.invalidateQueries({ queryKey: keys.conversations() })
      void client.invalidateQueries({ queryKey: keys.conversation(event.conversation_id) })
      if (event.conversation_id !== conversationId) selectConversation(event.conversation_id)
    } else if (event.type === 'disabled') {
      // The server has no key after all: refresh the status so the gates of 06 2.4 apply.
      void client.invalidateQueries({ queryKey: keys.status() })
    }
  }
  const stream = useAskStream(onTerminal)
  const { live } = stream

  const switchTo = (id: string | null): void => {
    stream.clear()
    setDrawer(null)
    selectConversation(id)
  }
  const send = (): void => {
    stream.ask(question, conversationId)
    setQuestion('')
  }
  const stop = (): void => {
    stream.clear()
    if (conversationId !== null) void client.invalidateQueries({ queryKey: keys.conversation(conversationId) })
  }
  const startNew = (): void => {
    const pending = live?.question ?? ''
    switchTo(null)
    if (question === '') setQuestion(pending)
  }

  const stale = conversationId !== null && conversation.data?.stale === true
  const disabledReason = gates.assistant ?? (stale ? t('assistant.stale') : null)

  const storedTurns: ThreadTurn[] =
    conversationId === null || conversation.data === undefined
      ? []
      : conversation.data.turns.map((turn) => ({
          key: `stored:${turn.seq}`,
          question: turn.question,
          segments: turn.display.segments,
          streaming: false,
          footer: turn.stop_reason === 'max_tokens' ? <TruncatedNote /> : undefined,
        }))
  const liveTurns: ThreadTurn[] =
    live === null || isStored(live, conversation.data)
      ? []
      : [
          {
            key: `live:${live.id}`,
            question: live.question,
            segments: live.answer.segments,
            streaming: stream.busy,
            footer: (
              <LiveTurnStatus
                turn={live}
                onRetry={() => stream.ask(live.question, live.conversationId)}
                onStartNew={startNew}
              />
            ),
          },
        ]

  return (
    <section className="flex h-full min-h-0 gap-4 p-6">
      <aside className="flex w-64 shrink-0 flex-col gap-3">
        <h1 className="text-xl font-semibold">{t('assistant.title')}</h1>
        <ConversationList
          selected={conversationId}
          onSelect={(id) => switchTo(id)}
          onNew={() => switchTo(null)}
          onDeleted={(id) => {
            if (id === conversationId) switchTo(null)
          }}
        />
      </aside>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3">
        {conversationId !== null && conversation.isError && (
          <ErrorPanel error={conversation.error} onRetry={() => void conversation.refetch()} />
        )}
        {stale && (
          <div
            role="note"
            className={`flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
          >
            <p className="flex-1">{t('assistant.stale')}</p>
            <button type="button" className={buttonClass.secondary} onClick={() => switchTo(null)}>
              {t('assistant.continueNew')}
            </button>
          </div>
        )}
        {conversationId !== null && conversation.isPending && liveTurns.length === 0 ? (
          <div className="h-40 flex-1 animate-pulse rounded-md bg-surface-alt" aria-busy="true" />
        ) : (
          <ChatThread
            className="flex-1"
            turns={[...storedTurns, ...liveTurns]}
            onOpenBadge={setDrawer}
            onOpenLink={(name, path) => setDrawer({ kind: 'note', path, name, title: name, note_type: null })}
            empty={<EmptyState icon={MessagesSquare} title={t('assistant.emptyThread')} />}
          />
        )}
        <QuestionForm
          value={question}
          onChange={setQuestion}
          onSubmit={send}
          onStop={stop}
          busy={stream.busy}
          disabledReason={disabledReason}
          disabledHint={gates.assistant === null ? undefined : t('assistant.disabledHint')}
          maxChars={maxChars}
        />
      </div>

      <CitationDrawer badge={drawer} onClose={() => setDrawer(null)} />
    </section>
  )
}
