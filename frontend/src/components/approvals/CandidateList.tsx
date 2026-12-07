import { TriangleExclamationPoint } from 'lucide-react'
import type { Candidate } from '@/api/types'
import { decisionLabel } from '@/components/approvals/CandidateReview'
import { formatSlideNumber } from '@/components/common/SlideImage'
import { useT } from '@/i18n'

export type CandidateListProps = {
  items: readonly Candidate[]
  selected: string | null
  onSelect: (path: string) => void
  /** The "all" tab also shows each candidate's decision. */
  showDecision: boolean
}

/** One row per candidate: target, slide number, link method, confidence, invalidated (06 6.4). */
export function CandidateList({ items, selected, onSelect, showDecision }: CandidateListProps) {
  const t = useT()
  return (
    <ul className="flex flex-col gap-1" aria-label={t('approvals.list')}>
      {items.map((candidate) => {
        const current = candidate.path === selected
        return (
          <li key={candidate.path}>
            <button
              type="button"
              aria-current={current || undefined}
              onClick={() => onSelect(candidate.path)}
              className={`flex w-full flex-col gap-0.5 rounded-md border px-3 py-2 text-left text-sm transition-colors ${
                current ? 'border-accent bg-accent/10' : 'border-transparent hover:bg-surface-alt'
              }`}
            >
              <span className="truncate font-medium">{candidate.target.name}</span>
              <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                <span>{t('slide.label', { number: formatSlideNumber(candidate.slide_number) })}</span>
                <span>{candidate.link_method}</span>
                {candidate.confidence !== null && (
                  <span>{t('approvals.confidence', { value: candidate.confidence.toFixed(2) })}</span>
                )}
                {showDecision && <span>{decisionLabel(t, candidate.decision)}</span>}
                {candidate.invalidated && (
                  <span className="inline-flex items-center gap-0.5 text-warning">
                    <TriangleExclamationPoint size={12} aria-hidden="true" />
                    {t('approvals.invalidated')}
                  </span>
                )}
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}
