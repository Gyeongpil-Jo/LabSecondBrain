import { useMutation } from '@tanstack/react-query'
import { LoaderCircle, TriangleExclamationPoint } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from 'react'
import { isApiError } from '@/api/client'
import { previewClip, saveClip } from '@/api/clip'
import type { ClipOverrides, ClipPreview, ClipSaveRequest, ClipTarget } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass, toneClass } from '@/components/common/styles'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { codeMessage, translate, useLanguage, useT } from '@/i18n'
import { pushNotice } from '@/lib/store'
import { openNote } from '@/nav'

const MarkdownPreview = lazy(() =>
  import('@/components/markdown/MarkdownPreview').then((module) => ({ default: module.MarkdownPreview })),
)

/** The seven editable values of 05 3.5, as the text of their inputs. */
export type ClipDraft = {
  title: string
  authors: string
  year: string
  venue: string
  doi: string
  citekey: string
  name: string
}

export function clipDraft(preview: ClipPreview): ClipDraft {
  const { result } = preview
  return {
    title: result.title,
    authors: result.authors.join('\n'),
    year: result.year === null ? '' : String(result.year),
    venue: result.venue,
    doi: result.doi ?? '',
    citekey: preview.citekey ?? '',
    name: preview.suggested_name,
  }
}

/** Only the values the person changed go to the server as `overrides`. */
export function clipOverrides(preview: ClipPreview, draft: ClipDraft): ClipOverrides | undefined {
  const base = clipDraft(preview)
  const overrides: ClipOverrides = {}
  if (draft.title !== base.title) overrides.title = draft.title.trim()
  if (draft.authors !== base.authors) {
    overrides.authors = draft.authors
      .split('\n')
      .map((author) => author.trim())
      .filter((author) => author !== '')
  }
  if (draft.year !== base.year) {
    const year = Number.parseInt(draft.year, 10)
    if (Number.isFinite(year)) overrides.year = year
  }
  if (draft.venue !== base.venue) overrides.venue = draft.venue.trim()
  if (draft.doi !== base.doi) overrides.doi = draft.doi.trim()
  if (draft.citekey !== base.citekey) overrides.citekey = draft.citekey.trim()
  if (draft.name !== base.name) overrides.name = draft.name.trim()
  return Object.keys(overrides).length === 0 ? undefined : overrides
}

/** After this long the fetch status adds that a clip can take up to 40 seconds (api/clip.ts). */
export const CLIP_SLOW_AFTER_MS = 10_000
const TICK_MS = 1_000

/** Milliseconds since `startedAt` while `active`, refreshed every second; 0 when idle. */
function useElapsed(active: boolean, startedAt: number): number {
  const [now, setNow] = useState(startedAt)
  useEffect(() => {
    if (!active) return undefined
    const timer = window.setInterval(() => setNow(Date.now()), TICK_MS)
    return () => window.clearInterval(timer)
  }, [active])
  return active ? Math.max(0, now - startedAt) : 0
}

/** The file name shown before saving (06 7.2 step 3). */
export function clipFileName(target: ClipTarget, draft: ClipDraft): string {
  return target === 'literature' ? `@${draft.citekey.trim()}.import.md` : draft.name.trim()
}

/** 06 7.2: clip a page, check what was extracted, choose literature or inbox, save. */
export function WebClipModal({ onClose }: { onClose: () => void }) {
  const t = useT()
  const gate = useFeatureGates().webClip
  const [url, setUrl] = useState('')
  const controller = useRef<AbortController | null>(null)
  const [startedAt, setStartedAt] = useState(0)
  const fetchPreview = useMutation({
    mutationFn: (address: string) => {
      controller.current?.abort()
      const next = new AbortController()
      controller.current = next
      return previewClip(address, next.signal)
    },
  })

  const fetchPage = (address: string): void => {
    setStartedAt(Date.now())
    fetchPreview.mutate(address)
  }
  const start = (event?: FormEvent): void => {
    event?.preventDefault()
    if (url.trim() === '') return
    fetchPage(url.trim())
  }
  const cancel = (): void => {
    controller.current?.abort()
    fetchPreview.reset()
  }
  const close = (): void => {
    controller.current?.abort()
    onClose()
  }

  const elapsed = useElapsed(fetchPreview.isPending, startedAt)
  const preview = fetchPreview.data
  const pdf =
    isApiError(fetchPreview.error) &&
    fetchPreview.error.code === 'not_html' &&
    fetchPreview.error.details?.detail === 'pdf'

  return (
    <Dialog open onClose={close} title={t('capture.clipTitle')} size="xl" closeOnBackdrop={false}>
      <div className="flex flex-col gap-4">
        {gate !== null && (
          <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="status">
            {gate}
          </p>
        )}
        <form className="flex items-end gap-2" onSubmit={start}>
          <label className="flex min-w-0 flex-1 flex-col gap-1 text-sm font-medium">
            {t('capture.clipUrl')}
            <input
              type="url"
              className={inputClass}
              value={url}
              placeholder="https://"
              onChange={(event) => setUrl(event.target.value)}
            />
          </label>
          {fetchPreview.isPending ? (
            <button type="button" className={buttonClass.secondary} onClick={cancel}>
              {t('capture.clipCancel')}
            </button>
          ) : (
            <button type="submit" className={buttonClass.primary} disabled={gate !== null || url.trim() === ''}>
              {t('capture.clipFetch')}
            </button>
          )}
        </form>
        {fetchPreview.isPending && (
          <div className="flex flex-col gap-1 text-sm text-muted" role="status" aria-live="polite">
            <p className="flex items-center gap-1.5">
              <LoaderCircle size={14} className="animate-spin text-accent" aria-hidden="true" />
              {t('capture.clipFetching', { seconds: Math.floor(elapsed / TICK_MS) })}
            </p>
            {elapsed >= CLIP_SLOW_AFTER_MS && <p>{t('capture.clipStillWorking')}</p>}
          </div>
        )}
        {fetchPreview.isError && (
          <div className="flex flex-col gap-2">
            <ErrorPanel error={fetchPreview.error} />
            {pdf && <p className="text-sm text-muted">{t('capture.clipPdfHint')}</p>}
          </div>
        )}
        {preview !== undefined && (
          <ClipResultView
            key={preview.clip_id}
            preview={preview}
            disabledReason={gate}
            onRefetch={() => fetchPage(preview.result.requested_url || url.trim())}
            onClose={close}
          />
        )}
      </div>
    </Dialog>
  )
}

function ClipResultView({
  preview,
  disabledReason,
  onRefetch,
  onClose,
}: {
  preview: ClipPreview
  disabledReason: string | null
  onRefetch: () => void
  onClose: () => void
}) {
  const t = useT()
  const language = useLanguage()
  const { result } = preview
  const [target, setTarget] = useState<ClipTarget>(preview.suggested_target)
  const [draft, setDraft] = useState<ClipDraft>(() => clipDraft(preview))
  const [conflictName, setConflictName] = useState<string | null>(null)
  const base = clipDraft(preview)
  const save = useMutation({
    mutationFn: (request: ClipSaveRequest) => saveClip(request),
    onSuccess: (saved) => {
      if (saved.filled_keys.length > 0) {
        pushNotice(
          'warning',
          translate(language, 'capture.savedFilled', {
            count: saved.filled_keys.length,
            keys: saved.filled_keys.join(', '),
          }),
        )
      }
      onClose()
      openNote(saved.path)
    },
    onError: (error) => {
      if (isApiError(error) && error.code === 'name_conflict') setConflictName(clipFileName(target, draft))
    },
  })

  const set = (key: keyof ClipDraft, value: string): void => {
    setDraft((current) => ({ ...current, [key]: value }))
    save.reset()
  }

  const fileName = clipFileName(target, draft)
  const citekeyConflict = target === 'literature' && preview.citekey_conflict && draft.citekey === base.citekey
  const nameConflict =
    (target === 'inbox' && preview.name_conflict && draft.name === base.name) || conflictName === fileName
  const missingName = target === 'literature' ? draft.citekey.trim() === '' : draft.name.trim() === ''
  const expired = isApiError(save.error) && save.error.code === 'clip_expired'
  const blocked = disabledReason !== null || citekeyConflict || nameConflict || missingName || save.isPending

  const submit = (): void => {
    const request: ClipSaveRequest = { clip_id: preview.clip_id, target }
    const overrides = clipOverrides(preview, draft)
    if (overrides !== undefined) request.overrides = overrides
    save.mutate(request)
  }

  const none = t('capture.clipNone')
  return (
    <div className="flex flex-col gap-4">
      <section aria-label={t('capture.preview')} className="flex flex-col gap-2">
        <h3 className="text-base font-semibold">{result.title || none}</h3>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="text-muted">{t('capture.clipAuthors')}</dt>
          <dd>{result.authors.length === 0 ? none : result.authors.join(', ')}</dd>
          <dt className="text-muted">{t('capture.clipYear')}</dt>
          <dd>{result.year ?? none}</dd>
          <dt className="text-muted">{t('capture.clipVenue')}</dt>
          <dd>{result.venue || none}</dd>
          <dt className="text-muted">{t('capture.clipDoi')}</dt>
          <dd className="font-mono text-xs">{result.doi ?? none}</dd>
          <dt className="text-muted">{t('capture.clipSite')}</dt>
          <dd>{result.site || none}</dd>
        </dl>
        <p className="text-sm text-muted">
          {t('capture.clipWords', { count: result.word_count })} · {t('capture.clipMath', { count: result.math_count })}
        </p>
        {result.warnings.length > 0 && (
          <div className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="status">
            <p className="flex items-center gap-1.5 font-medium">
              <TriangleExclamationPoint size={14} className="text-warning" aria-hidden="true" />
              {t('capture.clipWarningsTitle')}
            </p>
            <ul className="mt-1 list-disc pl-5">
              {result.warnings.map((code) => (
                <li key={code}>{codeMessage(language, 'clipWarning', code)}</li>
              ))}
            </ul>
          </div>
        )}
        <details className="text-sm" open>
          <summary className="cursor-pointer text-muted">{t('capture.clipContent')}</summary>
          <div className="capture-clip-markdown">
            <Suspense fallback={<pre className="capture-preview-text">{result.markdown}</pre>}>
              <MarkdownPreview source={result.markdown} variant="note" />
            </Suspense>
          </div>
        </details>
      </section>

      <fieldset className="flex flex-col gap-2">
        <legend className="text-sm font-medium">{t('capture.clipTarget')}</legend>
        <div className="flex gap-4 text-sm">
          {(['literature', 'inbox'] as const).map((value) => (
            <label key={value} className="flex items-center gap-1.5">
              <input
                type="radio"
                name="clip-target"
                value={value}
                checked={target === value}
                onChange={() => {
                  setTarget(value)
                  save.reset()
                }}
              />
              {value === 'literature' ? t('capture.clipLiterature') : t('capture.clipInbox')}
            </label>
          ))}
        </div>
        {target === 'literature' ? (
          <label className="flex flex-col gap-1 text-sm">
            {t('capture.clipCitekey')}
            <input
              className={inputClass}
              value={draft.citekey}
              onChange={(event) => set('citekey', event.target.value)}
            />
          </label>
        ) : (
          <label className="flex flex-col gap-1 text-sm">
            {t('capture.clipName')}
            <input className={inputClass} value={draft.name} onChange={(event) => set('name', event.target.value)} />
          </label>
        )}
        <p className="text-sm text-muted">{t('capture.clipWillCreate', { name: fileName })}</p>
        {citekeyConflict && (
          <p className="text-sm text-critical" role="alert">
            {t('capture.clipCitekeyConflict')}
          </p>
        )}
        {nameConflict && (
          <p className="text-sm text-critical" role="alert">
            {t('capture.clipNameConflict')}
          </p>
        )}
      </fieldset>

      <details className="text-sm">
        <summary className="cursor-pointer font-medium">{t('capture.clipOverrides')}</summary>
        <div className="mt-2 grid grid-cols-2 gap-3">
          <label className="col-span-2 flex flex-col gap-1">
            {t('capture.clipTitleField')}
            <input className={inputClass} value={draft.title} onChange={(event) => set('title', event.target.value)} />
          </label>
          <label className="col-span-2 flex flex-col gap-1">
            {t('capture.clipAuthors')}
            <textarea
              className={inputClass}
              rows={3}
              value={draft.authors}
              placeholder={t('capture.clipAuthorsHint')}
              onChange={(event) => set('authors', event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1">
            {t('capture.clipYear')}
            <input
              className={inputClass}
              inputMode="numeric"
              value={draft.year}
              onChange={(event) => set('year', event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1">
            {t('capture.clipDoi')}
            <input className={inputClass} value={draft.doi} onChange={(event) => set('doi', event.target.value)} />
          </label>
          <label className="col-span-2 flex flex-col gap-1">
            {t('capture.clipVenue')}
            <input className={inputClass} value={draft.venue} onChange={(event) => set('venue', event.target.value)} />
          </label>
        </div>
      </details>

      {save.isError && !expired && <ErrorPanel error={save.error} />}
      {expired && (
        <div
          className={`flex items-center gap-3 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
          role="alert"
        >
          <span className="flex-1">{t('capture.clipExpired')}</span>
          <button type="button" className={buttonClass.secondary} onClick={onRefetch}>
            {t('capture.clipRefetch')}
          </button>
        </div>
      )}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onClose}>
          {t('common.cancel')}
        </button>
        <button
          type="button"
          className={buttonClass.primary}
          disabled={blocked}
          title={disabledReason ?? undefined}
          onClick={submit}
        >
          {save.isPending ? t('capture.clipSaving') : t('capture.clipSave')}
        </button>
      </div>
    </div>
  )
}
