import { MessageSquarePlus, RotateCcw } from 'lucide-react'
import type { ReactNode } from 'react'
import { CLIENT_NETWORK, isApiError } from '@/api/client'
import { RETRYABLE_CLAUDE_CODES } from '@/api/codes'
import type { AssistantErrorEvent } from '@/api/types'
import type { LiveTurn } from '@/components/assistant/useAskStream'
import { buttonClass, toneClass } from '@/components/common/styles'
import { codeMessage, errorMessage, translate, useLanguage, useT } from '@/i18n'

/**
 * Local conversation checks of 04 3.1 and 3.5, and a conversation deleted meanwhile
 * (core/assistant.py `conversation_not_found`): the answer is "start a new conversation".
 */
const NEW_CONVERSATION_CODES: ReadonlySet<string> = new Set([
  'conversation_too_long',
  'conversation_stale',
  'conversation_busy',
  'conversation_not_found',
])

/** "Try again" only for the retryable codes of 04 1.4 (06 6.7). */
export function canRetry(error: AssistantErrorEvent): boolean {
  return error.retryable && RETRYABLE_CLAUDE_CODES.has(error.code)
}

export function TruncatedNote() {
  const t = useT()
  return (
    <p role="note" className={`rounded-md border px-3 py-2 text-xs ${toneClass.warning}`}>
      {t('assistant.truncated')}
    </p>
  )
}

export type LiveTurnStatusProps = {
  turn: LiveTurn
  onRetry: () => void
  onStartNew: () => void
}

/** What happened to the question in flight: answering, cut off, failed, or Claude disabled (06 3.5). */
export function LiveTurnStatus({ turn, onRetry, onStartNew }: LiveTurnStatusProps) {
  const t = useT()
  const language = useLanguage()
  const { answer, failure } = turn

  if (failure !== null) {
    const retry = isApiError(failure) && failure.code === CLIENT_NETWORK
    const requestId = isApiError(failure) ? failure.requestId : null
    return (
      <ErrorBox message={errorMessage(language, failure)} requestId={requestId}>
        {retry && <RetryButton onRetry={onRetry} />}
      </ErrorBox>
    )
  }
  if (answer.phase === 'streaming') {
    return (
      <p role="status" className="text-xs text-muted">
        {t('assistant.answering')}
      </p>
    )
  }
  if (answer.phase === 'disabled') {
    return (
      <p role="alert" className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}>
        {translate(language, 'gate.claudeNoApiKey')}
      </p>
    )
  }
  if (answer.phase === 'error' && answer.error !== null) {
    const error = answer.error
    return (
      <ErrorBox message={codeMessage(language, 'claude', error.code)} requestId={error.request_id}>
        {canRetry(error) && <RetryButton onRetry={onRetry} />}
        {NEW_CONVERSATION_CODES.has(error.code) && (
          <button type="button" className={buttonClass.secondary} onClick={onStartNew}>
            <MessageSquarePlus size={14} aria-hidden="true" />
            {t('assistant.startNew')}
          </button>
        )}
      </ErrorBox>
    )
  }
  if (answer.done?.stop_reason === 'max_tokens') return <TruncatedNote />
  return null
}

function RetryButton({ onRetry }: { onRetry: () => void }) {
  const t = useT()
  return (
    <button type="button" className={buttonClass.secondary} onClick={onRetry}>
      <RotateCcw size={14} aria-hidden="true" />
      {t('common.retry')}
    </button>
  )
}

function ErrorBox({
  message,
  requestId,
  children,
}: {
  message: string
  requestId: string | null
  children?: ReactNode
}) {
  const t = useT()
  return (
    <div role="alert" className={`flex flex-col gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.critical}`}>
      <p>{message}</p>
      {requestId !== null && <p className="font-mono text-xs text-muted">{t('common.requestId', { id: requestId })}</p>}
      <div className="flex flex-wrap gap-2 empty:hidden">{children}</div>
    </div>
  )
}
