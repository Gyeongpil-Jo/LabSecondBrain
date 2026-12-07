import { SendHorizontal, Square } from 'lucide-react'
import { useId, type KeyboardEvent } from 'react'
import { buttonClass, inputClass } from '@/components/common/styles'
import { useT } from '@/i18n'

/** 05 3.11: questions are 1–4,000 characters when capabilities are not loaded yet. */
export const DEFAULT_QUESTION_MAX_CHARS = 4_000

/** Length as the server counts it: code points, not UTF-16 units. */
export function questionLength(text: string): number {
  return Array.from(text).length
}

export type QuestionFormProps = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  onStop: () => void
  /** An answer is arriving: "Stop" replaces "Ask". */
  busy: boolean
  /** Why the input is off (Claude disabled, read-only conversation); null when it is on. */
  disabledReason: string | null
  /** Extra line under a disabled input. */
  disabledHint?: string
  maxChars: number
}

/** The question input: Enter sends, Shift+Enter adds a line (06 6.7). */
export function QuestionForm({
  value,
  onChange,
  onSubmit,
  onStop,
  busy,
  disabledReason,
  disabledHint,
  maxChars,
}: QuestionFormProps) {
  const t = useT()
  const id = useId()
  const disabled = disabledReason !== null
  const remaining = maxChars - questionLength(value)
  const canSend = !disabled && !busy && value.trim() !== '' && remaining >= 0

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    // Enter that ends an IME composition (Korean input) must not send.
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    if (canSend) onSubmit()
  }

  return (
    <form
      className="flex flex-col gap-1.5"
      onSubmit={(event) => {
        event.preventDefault()
        if (canSend) onSubmit()
      }}
    >
      <label className="sr-only" htmlFor={`${id}-question`}>
        {t('assistant.question')}
      </label>
      <textarea
        id={`${id}-question`}
        className={`${inputClass} min-h-20 resize-y`}
        value={value}
        placeholder={t('assistant.placeholder')}
        disabled={disabled}
        aria-describedby={disabled ? `${id}-reason` : `${id}-count`}
        aria-invalid={remaining < 0 || undefined}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="flex items-center gap-2">
        {disabled ? (
          <p id={`${id}-reason`} className="flex-1 text-xs text-muted">
            {disabledReason}
            {disabledHint !== undefined && ` ${disabledHint}`}
          </p>
        ) : (
          <p id={`${id}-count`} className={`flex-1 text-xs ${remaining < 0 ? 'text-critical' : 'text-muted'}`}>
            {remaining < 0
              ? t('assistant.tooLong', { count: -remaining })
              : t('assistant.remaining', { count: remaining })}
          </p>
        )}
        {busy ? (
          <button type="button" className={buttonClass.secondary} onClick={onStop}>
            <Square size={14} aria-hidden="true" />
            {t('assistant.stop')}
          </button>
        ) : (
          <button type="submit" className={buttonClass.primary} disabled={!canSend}>
            <SendHorizontal size={14} aria-hidden="true" />
            {t('assistant.send')}
          </button>
        )}
      </div>
    </form>
  )
}
