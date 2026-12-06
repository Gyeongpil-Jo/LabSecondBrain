import { useLayoutEffect, useRef, type ReactNode } from 'react'
import type { Badge } from '@/api/types'
import { AnswerView, type DisplaySegment } from '@/components/assistant/AnswerView'
import { useT } from '@/i18n'

export type ThreadTurn = {
  key: string
  question: string
  segments: readonly DisplaySegment[]
  streaming: boolean
  /** Status under the answer: errors, retry, truncation. */
  footer?: ReactNode
}

export type ChatThreadProps = {
  turns: readonly ThreadTurn[]
  onOpenBadge: (badge: Badge) => void
  onOpenLink: (name: string, path: string) => void
  /** Shown when there are no turns. */
  empty?: ReactNode
  className?: string
}

/** How close to the bottom (px) still counts as "reading the end": the thread then follows new text. */
const FOLLOW_THRESHOLD_PX = 48

/**
 * The turns of one conversation. The list follows the answer down only while
 * the reader is at the bottom (06 3.5); scrolling up stops it.
 */
export function ChatThread({ turns, onOpenBadge, onOpenLink, empty, className = '' }: ChatThreadProps) {
  const t = useT()
  const scroller = useRef<HTMLDivElement>(null)
  const following = useRef(true)

  useLayoutEffect(() => {
    const element = scroller.current
    if (element !== null && following.current) element.scrollTop = element.scrollHeight
  })

  const onScroll = (): void => {
    const element = scroller.current
    if (element === null) return
    following.current = element.scrollHeight - element.scrollTop - element.clientHeight <= FOLLOW_THRESHOLD_PX
  }

  return (
    <div
      ref={scroller}
      onScroll={onScroll}
      className={`assistant-thread min-h-0 overflow-auto ${className}`}
      role="log"
      aria-label={t('assistant.thread')}
      aria-busy={turns.some((turn) => turn.streaming) || undefined}
    >
      {turns.length === 0 ? (
        empty
      ) : (
        <ol className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6">
          {turns.map((turn) => (
            <li key={turn.key} className="flex flex-col gap-3">
              <p className="assistant-question self-end rounded-lg bg-surface-alt px-3 py-2 text-sm">{turn.question}</p>
              <AnswerView
                segments={turn.segments}
                streaming={turn.streaming}
                onOpenBadge={onOpenBadge}
                onOpenLink={onOpenLink}
              />
              {turn.footer}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
