import { RotateCcw } from 'lucide-react'
import { isApiError } from '@/api/client'
import { buttonClass } from '@/components/common/styles'
import { errorMessage, useLanguage, useT } from '@/i18n'

export type ErrorPanelProps = {
  /** Usually an ApiError; its `code` picks the message and its request id is shown (06 6.1). */
  error: unknown
  /** Shown for read requests: a "Try again" button. */
  onRetry?: () => void
  /** Heading; defaults to "Something went wrong". */
  title?: string
  className?: string
}

/** The error state of one area. The rest of the screen keeps working. */
export function ErrorPanel({ error, onRetry, title, className = '' }: ErrorPanelProps) {
  const t = useT()
  const language = useLanguage()
  const requestId = isApiError(error) ? error.requestId : null
  return (
    <div role="alert" className={`rounded-md border border-critical/40 bg-critical/5 px-4 py-3 text-sm ${className}`}>
      <p className="font-medium text-critical">{title ?? t('common.errorTitle')}</p>
      <p className="mt-1 text-fg">{errorMessage(language, error)}</p>
      {requestId !== null && (
        <p className="mt-1 font-mono text-xs text-muted">{t('common.requestId', { id: requestId })}</p>
      )}
      {onRetry !== undefined && (
        <button type="button" className={`${buttonClass.secondary} mt-3`} onClick={onRetry}>
          <RotateCcw size={14} aria-hidden="true" />
          {t('common.retry')}
        </button>
      )}
    </div>
  )
}
