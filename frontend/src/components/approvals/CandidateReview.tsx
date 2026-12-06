import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, FilePenLine, TriangleExclamationPoint, Undo2, X } from 'lucide-react'
import type { ReactNode } from 'react'
import { decideApproval, getApprovalDetail } from '@/api/approvals'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import type { Candidate, CandidateDetail, Decision } from '@/api/types'
import { EvidenceText } from '@/components/approvals/EvidenceText'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { SlideImage } from '@/components/common/SlideImage'
import { buttonClass, toneClass } from '@/components/common/styles'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { errorMessage, useLanguage, useT, type Translate } from '@/i18n'
import { pushNotice } from '@/lib/store'
import { openNote } from '@/nav'

type DecideValue = 'approved' | 'rejected'

export function decisionLabel(t: Translate, decision: Decision): string {
  if (decision === 'approved') return t('approvals.decisionApproved')
  if (decision === 'rejected') return t('approvals.decisionRejected')
  return t('approvals.decisionPending')
}

/** A rejected auto-link record has an empty reason and no confidence: no model output to show (06 6.4). */
export function hasModelOutput(candidate: Candidate): boolean {
  return candidate.reason.trim() !== '' || candidate.confidence !== null
}

export type CandidateReviewProps = {
  path: string
  /** Called after a decision was stored; the page moves to the next candidate. */
  onDecided: (candidate: Candidate) => void
}

/** Evidence on the left, target and record on the right, decision buttons below (06 6.4). */
export function CandidateReview({ path, onDecided }: CandidateReviewProps) {
  const t = useT()
  const detail = useQuery({
    queryKey: keys.approvalDetail(path),
    queryFn: ({ signal }) => getApprovalDetail(path, signal),
  })

  if (detail.isPending) {
    return (
      <div className="h-64 animate-pulse rounded-md bg-surface-alt" aria-busy="true" aria-label={t('common.loading')} />
    )
  }
  if (detail.isError) return <ErrorPanel error={detail.error} onRetry={() => void detail.refetch()} />
  return <CandidateView candidate={detail.data} onDecided={onDecided} />
}

function CandidateView({ candidate, onDecided }: { candidate: CandidateDetail; onDecided: (c: Candidate) => void }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const spanMissing = candidate.evidence_span === null

  const decide = useMutation({
    mutationFn: (decision: DecideValue) => decideApproval(candidate.path, decision, candidate.sha256),
    onSuccess: (result) => {
      client.setQueryData<CandidateDetail>(keys.approvalDetail(candidate.path), (old) =>
        old === undefined ? old : { ...old, ...result.candidate },
      )
      void client.invalidateQueries({ queryKey: keys.approvals().slice(0, 2) })
      // sync is null when no worker supervisor runs: the decision is saved, nothing was queued.
      if (result.sync !== null) trackJob(client, result.sync, language)
      const name = result.candidate.target.name
      pushNotice(
        'success',
        result.candidate.decision === 'approved'
          ? t('approvals.decidedApproved', { name })
          : t('approvals.decidedRejected', { name }),
      )
      onDecided(result.candidate)
    },
    onError: (error) => {
      // 409 write_conflict: re-read the candidate and do not send the decision again.
      if (isApiError(error) && (error.code === 'write_conflict' || error.code === 'evidence_not_found')) {
        void client.invalidateQueries({ queryKey: keys.approvalDetail(candidate.path) })
        void client.invalidateQueries({ queryKey: keys.approvals().slice(0, 2) })
      }
      const conflict = isApiError(error) && error.code === 'write_conflict'
      pushNotice(conflict ? 'warning' : 'critical', conflict ? t('approvals.conflict') : errorMessage(language, error))
    },
  })

  const approveBlocked = gates.write ?? (spanMissing ? t('approvals.evidenceMissing') : null)
  const button = (decision: DecideValue, label: string, icon: ReactNode, style: string, blocked: string | null) => (
    <button
      type="button"
      className={style}
      disabled={blocked !== null || decide.isPending}
      title={blocked ?? undefined}
      onClick={() => decide.mutate(decision)}
    >
      {icon}
      {label}
    </button>
  )

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <section aria-label={t('approvals.evidence')} className="flex flex-col gap-3">
          <h2 className="text-sm font-semibold">{t('approvals.evidence')}</h2>
          <SlideImage path={candidate.slide_image_path} slideNumber={candidate.slide_number} />
          {spanMissing && (
            <p role="alert" className={`rounded-md border px-3 py-2 text-sm ${toneClass.critical}`}>
              {t('approvals.evidenceMissing')}
            </p>
          )}
          {candidate.invalidated && !spanMissing && (
            <p
              role="note"
              className={`flex items-start gap-1.5 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
            >
              <TriangleExclamationPoint size={14} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
              {t('approvals.invalidatedWarning')}
            </p>
          )}
          <div>
            <h3 className="text-xs font-medium text-muted">{t('approvals.slideText')}</h3>
            {candidate.slide_text === null ? (
              <p className="mt-1 text-sm text-muted">{t('approvals.slideGone')}</p>
            ) : candidate.slide_text === '' ? (
              <p className="mt-1 text-sm text-muted">{t('approvals.noSlideText')}</p>
            ) : (
              <EvidenceText className="mt-1" text={candidate.slide_text} span={candidate.evidence_span} />
            )}
          </div>
          <div>
            <h3 className="text-xs font-medium text-muted">{t('approvals.evidenceSentence')}</h3>
            <p className="mt-1 text-sm whitespace-pre-wrap">{candidate.evidence_sentence}</p>
          </div>
        </section>

        <section aria-label={t('approvals.target')} className="flex flex-col gap-3">
          <h2 className="text-sm font-semibold">{t('approvals.target')}</h2>
          <TargetSummary candidate={candidate} />
          {hasModelOutput(candidate) && (
            <div className={`rounded-md border px-3 py-2 ${toneClass.info}`}>
              <h3 className="text-xs font-semibold">{t('approvals.modelOutput')}</h3>
              <p className="text-xs text-muted">{t('approvals.modelOutputHint')}</p>
              <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                <dt className="text-muted">{t('approvals.reason')}</dt>
                <dd className="whitespace-pre-wrap">{candidate.reason}</dd>
                <dt className="text-muted">{t('approvals.confidenceLabel')}</dt>
                <dd>{candidate.confidence === null ? t('approvals.noConfidence') : candidate.confidence.toFixed(2)}</dd>
              </dl>
            </div>
          )}
          <RecordFields candidate={candidate} />
        </section>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <span className="text-sm text-muted">
          {t('approvals.currentDecision', { decision: decisionLabel(t, candidate.decision) })}
        </span>
        <span className="flex-1" />
        {candidate.decision === 'pending' && (
          <>
            {button(
              'rejected',
              t('approvals.reject'),
              <X size={14} aria-hidden="true" />,
              buttonClass.secondary,
              gates.write,
            )}
            {button(
              'approved',
              t('approvals.approve'),
              <Check size={14} aria-hidden="true" />,
              buttonClass.primary,
              approveBlocked,
            )}
          </>
        )}
        {candidate.decision === 'approved' &&
          button(
            'rejected',
            t('approvals.unlink'),
            <Undo2 size={14} aria-hidden="true" />,
            buttonClass.danger,
            gates.write,
          )}
        {candidate.decision === 'rejected' &&
          button(
            'approved',
            t('approvals.approveAgain'),
            <Check size={14} aria-hidden="true" />,
            buttonClass.primary,
            approveBlocked,
          )}
        <button
          type="button"
          className={buttonClass.ghost}
          title={t('approvals.openInEditorHint')}
          onClick={() => openNote(candidate.path)}
        >
          <FilePenLine size={14} aria-hidden="true" />
          {t('approvals.openInEditor')}
        </button>
      </div>
      {gates.write !== null && <p className="text-xs text-muted">{gates.write}</p>}
    </div>
  )
}

function TargetSummary({ candidate }: { candidate: CandidateDetail }) {
  const t = useT()
  const { target } = candidate
  return (
    <div className="flex flex-col gap-2">
      <p className="text-base font-medium">
        <NoteLink name={target.name} path={target.path}>
          {target.title ?? target.name}
        </NoteLink>
      </p>
      {target.path === null ? (
        <p className="text-sm text-muted">{t('approvals.targetMissing')}</p>
      ) : (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="text-muted">{t('approvals.targetType')}</dt>
          <dd>{target.type ?? '—'}</dd>
          <dt className="text-muted">{t('approvals.targetPath')}</dt>
          <dd className="font-mono text-xs break-all">{target.path}</dd>
        </dl>
      )}
      <div>
        <h3 className="text-xs font-medium text-muted">{t('approvals.excerpt')}</h3>
        {candidate.target_excerpt === null || candidate.target_excerpt === '' ? (
          <p className="mt-1 text-sm text-muted">{t('approvals.noExcerpt')}</p>
        ) : (
          <p className="mt-1 max-h-48 overflow-auto rounded-md bg-surface-alt p-2 text-sm whitespace-pre-wrap">
            {candidate.target_excerpt}
          </p>
        )}
      </div>
    </div>
  )
}

function RecordFields({ candidate }: { candidate: CandidateDetail }) {
  const t = useT()
  const rows: [string, string | null][] = [
    [t('approvals.linkMethod'), candidate.link_method],
    [t('approvals.sourcePath'), candidate.source_path],
    [t('approvals.sourceSha256'), candidate.source_sha256],
    [t('approvals.contentHash'), candidate.content_hash],
    [t('approvals.slideHash'), candidate.slide_hash],
    [t('approvals.targetSha256'), candidate.target_sha256],
  ]
  return (
    <div className="text-sm">
      <h3 className="text-xs font-medium text-muted">{t('approvals.details')}</h3>
      <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="font-mono text-xs break-all">{value ?? '—'}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
