// "관련 PPT 슬라이드" of the Workspace link panel (06 6.2). Automatic Track A
// links (link_method set, no candidate file) can be unlinked (D-17, 05 3.6).

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Unlink } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { unlinkAutoLink } from '@/api/approvals'
import { isApiError } from '@/api/client'
import { areaKey, keys } from '@/api/keys'
import { getRelatedSlides } from '@/api/notes'
import type { RelatedSlide } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteLink } from '@/components/common/NoteLink'
import { SlideImage, formatSlideNumber } from '@/components/common/SlideImage'
import { buttonClass, linkClass } from '@/components/common/styles'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { errorMessage, useLanguage, useT } from '@/i18n'
import { pushNotice } from '@/lib/store'

/** Track A automatic links have a link method but no candidate file (05 3.2). */
export function isAutoLink(slide: RelatedSlide): boolean {
  return slide.candidate_path === null && slide.link_method !== null
}

export function approvalsUrl(candidatePath: string): string {
  return `/approvals?path=${encodeURIComponent(candidatePath)}`
}

function slideKey(slide: RelatedSlide): string {
  return `${slide.import_path}#${slide.slide_number}#${slide.candidate_path ?? ''}`
}

export function RelatedSlides({ path }: { path: string }) {
  const t = useT()
  const related = useQuery({
    queryKey: keys.relatedSlides(path),
    queryFn: ({ signal }) => getRelatedSlides(path, signal),
  })
  if (related.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (related.isError) return <ErrorPanel error={related.error} onRetry={() => void related.refetch()} />
  const items = related.data.items
  if (items.length === 0) return <p className="text-sm text-muted">{t('workspace.noSlides')}</p>
  return (
    <ul className="flex flex-col gap-3">
      {items.map((slide) => (
        <RelatedSlideItem key={slideKey(slide)} slide={slide} notePath={path} />
      ))}
    </ul>
  )
}

function RelatedSlideItem({ slide, notePath }: { slide: RelatedSlide; notePath: string }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const [confirming, setConfirming] = useState(false)
  const [existing, setExisting] = useState<string | null>(null)
  const number = formatSlideNumber(slide.slide_number)

  const unlink = useMutation({
    mutationFn: () =>
      unlinkAutoLink({ import_path: slide.import_path, slide_number: slide.slide_number, target_note: notePath }),
    onSuccess: ({ sync }) => {
      setConfirming(false)
      pushNotice('success', t('workspace.unlinked'))
      void client.invalidateQueries({ queryKey: keys.relatedSlides(notePath) })
      void client.invalidateQueries({ queryKey: areaKey('approvals') })
      // null when no worker supervisor runs: the candidate is written, no sync was queued.
      if (sync !== null) trackJob(client, sync, language)
    },
    onError: (error) => {
      setConfirming(false)
      if (isApiError(error) && error.code === 'auto_link_not_found') {
        pushNotice('info', t('workspace.alreadyUnlinked'))
        void client.invalidateQueries({ queryKey: keys.relatedSlides(notePath) })
        return
      }
      if (isApiError(error) && error.code === 'note_exists') {
        const candidate = error.details?.path
        setExisting(typeof candidate === 'string' ? candidate : null)
        return
      }
      pushNotice('critical', errorMessage(language, error))
    },
  })

  return (
    <li className="flex flex-col gap-1.5 rounded-md border border-border p-2" data-testid="related-slide">
      <SlideImage path={slide.image_path} alt={t('slide.label', { number })} />
      <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
        <NoteLink name={slide.deck} path={slide.import_path} className="font-medium" />
        <span className="text-muted">{t('slide.label', { number })}</span>
      </div>
      {slide.link_method !== null && (
        <p className="text-xs text-muted">{t('workspace.linkMethod', { method: slide.link_method })}</p>
      )}
      {slide.evidence_sentence !== null && slide.evidence_sentence !== '' && (
        <blockquote className="border-l-2 border-border pl-2 text-xs text-fg">{slide.evidence_sentence}</blockquote>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {slide.candidate_path !== null && (
          <Link to={approvalsUrl(slide.candidate_path)} className={`${linkClass} text-xs`}>
            {t('workspace.openCandidate')}
          </Link>
        )}
        {isAutoLink(slide) && (
          <button
            type="button"
            className={`${buttonClass.ghost} text-xs`}
            disabled={gates.write !== null || unlink.isPending}
            title={gates.write ?? undefined}
            onClick={() => setConfirming(true)}
          >
            <Unlink size={12} aria-hidden="true" />
            {t('workspace.unlink')}
          </button>
        )}
      </div>
      {existing !== null && (
        <p className="text-xs text-warning" role="alert">
          {t('workspace.candidateExists')}{' '}
          <Link to={approvalsUrl(existing)} className={linkClass}>
            {t('workspace.openExistingCandidate')}
          </Link>
        </p>
      )}
      <Dialog
        open={confirming}
        onClose={() => setConfirming(false)}
        size="sm"
        title={t('workspace.unlinkTitle')}
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(false)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className={buttonClass.danger}
              disabled={unlink.isPending}
              onClick={() => unlink.mutate()}
            >
              {t('workspace.unlinkConfirm')}
            </button>
          </>
        }
      >
        <p className="text-sm">{t('workspace.unlinkBody', { deck: slide.deck, number })}</p>
      </Dialog>
    </li>
  )
}
