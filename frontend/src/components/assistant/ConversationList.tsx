import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { MessageSquarePlus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { deleteConversation, listConversations } from '@/api/assistant'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import type { ConversationSummary } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, iconButtonClass } from '@/components/common/styles'
import { errorMessage, useLanguage, useT, type Language } from '@/i18n'
import { pushNotice } from '@/lib/store'

export function formatUpdatedAt(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

export type ConversationListProps = {
  selected: string | null
  onSelect: (id: string) => void
  onNew: () => void
  /** A conversation was deleted (or was already gone). */
  onDeleted: (id: string) => void
}

/** The left column of 06 6.7: saved conversations, "New conversation", delete with confirmation. */
export function ConversationList({ selected, onSelect, onNew, onDeleted }: ConversationListProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const list = useQuery({
    queryKey: keys.conversations(),
    queryFn: ({ signal }) => listConversations({}, signal),
  })
  const [confirming, setConfirming] = useState<ConversationSummary | null>(null)

  const forget = (id: string): void => {
    client.removeQueries({ queryKey: keys.conversation(id) })
    void client.invalidateQueries({ queryKey: keys.conversations() })
    onDeleted(id)
  }
  const remove = useMutation({
    mutationFn: (id: string) => deleteConversation(id),
    onSuccess: (_result, id) => forget(id),
    onError: (error, id) => {
      if (isApiError(error) && error.code === 'conversation_not_found') forget(id)
      else pushNotice('critical', errorMessage(language, error))
    },
    onSettled: () => setConfirming(null),
  })

  return (
    <nav className="flex min-h-0 flex-col gap-2" aria-label={t('assistant.conversations')}>
      <button type="button" className={buttonClass.secondary} onClick={onNew}>
        <MessageSquarePlus size={14} aria-hidden="true" />
        {t('assistant.newConversation')}
      </button>
      <div className="min-h-0 flex-1 overflow-auto">
        {list.isPending ? (
          <div className="h-24 animate-pulse rounded-md bg-surface-alt" aria-busy="true" />
        ) : list.isError ? (
          <ErrorPanel error={list.error} onRetry={() => void list.refetch()} />
        ) : list.data.items.length === 0 ? (
          <p className="px-2 py-4 text-sm text-muted">{t('assistant.noConversations')}</p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {list.data.items.map((conversation) => {
              const current = conversation.id === selected
              return (
                <li key={conversation.id} className="group flex items-center gap-1">
                  <button
                    type="button"
                    aria-current={current || undefined}
                    onClick={() => onSelect(conversation.id)}
                    className={`flex min-w-0 flex-1 flex-col rounded-md px-2 py-1.5 text-left text-sm ${
                      current ? 'bg-accent/10 text-fg' : 'hover:bg-surface-alt'
                    }`}
                  >
                    <span className="truncate font-medium">{conversation.title}</span>
                    <span className="text-xs text-muted">
                      {t('assistant.turns', { count: conversation.turns })} ·{' '}
                      {formatUpdatedAt(language, conversation.updated_at)}
                    </span>
                  </button>
                  <button
                    type="button"
                    className={iconButtonClass}
                    aria-label={t('assistant.deleteConversation', { title: conversation.title })}
                    onClick={() => setConfirming(conversation)}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>
      <Dialog
        open={confirming !== null}
        onClose={() => setConfirming(null)}
        title={t('assistant.deleteTitle')}
        description={t('assistant.deleteDescription', { title: confirming?.title ?? '' })}
        size="sm"
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(null)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className={buttonClass.danger}
              disabled={remove.isPending}
              onClick={() => {
                if (confirming !== null) remove.mutate(confirming.id)
              }}
            >
              <Trash2 size={14} aria-hidden="true" />
              {t('assistant.delete')}
            </button>
          </>
        }
      />
    </nav>
  )
}
