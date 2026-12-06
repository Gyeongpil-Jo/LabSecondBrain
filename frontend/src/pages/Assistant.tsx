import { useId, useState } from 'react'
import { EmptyState } from '@/components/common/EmptyState'
import { buttonClass, inputClass } from '@/components/common/styles'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'

/**
 * Placeholder until the Assistant screen of 06 6.7 is built. It already reads
 * the Claude gate of 06 2.4: without an API key only the question input is off.
 */
export function Component() {
  const t = useT()
  const gates = useFeatureGates()
  const [question, setQuestion] = useState('')
  const reasonId = useId()
  const disabled = gates.assistant !== null
  return (
    <section className="flex flex-col gap-4 p-6">
      <h1 className="text-xl font-semibold">{t('nav.assistant')}</h1>
      <EmptyState title={t('pages.placeholder')} />
      <form className="flex flex-col gap-2" onSubmit={(event) => event.preventDefault()}>
        <label className="text-sm font-medium" htmlFor={`${reasonId}-question`}>
          {t('pages.assistantQuestion')}
        </label>
        <textarea
          id={`${reasonId}-question`}
          className={`${inputClass} min-h-24`}
          value={question}
          placeholder={t('pages.assistantPlaceholder')}
          disabled={disabled}
          aria-describedby={disabled ? reasonId : undefined}
          onChange={(event) => setQuestion(event.target.value)}
        />
        {disabled && (
          <p id={reasonId} className="text-sm text-muted">
            {gates.assistant} {t('pages.assistantDisabledHint')}
          </p>
        )}
        <button
          type="submit"
          className={`${buttonClass.primary} self-end`}
          disabled={disabled || question.trim() === ''}
        >
          {t('pages.assistantSend')}
        </button>
      </form>
    </section>
  )
}
