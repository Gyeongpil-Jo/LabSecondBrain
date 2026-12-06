import { splitEvidence } from '@/components/approvals/evidence'

export type EvidenceTextProps = {
  /** slide_text of the candidate detail, drawn as plain text (06 3.4). */
  text: string
  /** evidence_span in code points; null draws the text without a highlight. */
  span: readonly [number, number] | null
  className?: string
}

/** The slide text with the evidence span wrapped in <mark> (06 6.4). */
export function EvidenceText({ text, span, className = '' }: EvidenceTextProps) {
  const parts = splitEvidence(text, span)
  return (
    <p className={`text-sm whitespace-pre-wrap text-fg ${className}`} data-testid="slide-text">
      {parts === null ? (
        text
      ) : (
        <>
          {parts.before}
          <mark className="rounded-sm bg-mark px-0.5 text-fg">{parts.evidence}</mark>
          {parts.after}
        </>
      )}
    </p>
  )
}
