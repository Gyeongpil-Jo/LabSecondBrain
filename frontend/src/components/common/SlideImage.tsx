import { ImageOff } from 'lucide-react'
import { useState } from 'react'
import { attachmentFileUrl } from '@/api/attachments'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'

/** D-16, 06 6.2: slide numbers are written with at least two digits (`Slide 07`, `Slide 100`). */
export function formatSlideNumber(n: number): string {
  return String(n).padStart(2, '0')
}

export type SlideImageProps = {
  /** Vault path of the rendered PNG (image_path, slide_image_path); null when it was not rendered. */
  path: string | null
  /** 1-based slide number; shown as `Slide 07` under the image. */
  slideNumber?: number
  /** The slide text, shown when there is no image (06 6.1 text alternative). */
  text?: string | null
  /** Alternative text; defaults to the slide label. */
  alt?: string
  className?: string
}

type Problem = 'disabled' | 'missing' | 'failed' | null

/**
 * A slide image from GET /api/attachments/file. When rendering is off
 * (capabilities.tools.ppt_render), the path is null or the image fails to
 * load, it states the reason and shows the slide text instead (06 2.4, 6.1).
 */
export function SlideImage({ path, slideNumber, text, alt, className = '' }: SlideImageProps) {
  const t = useT()
  const gates = useFeatureGates()
  const [failedPath, setFailedPath] = useState<string | null>(null)
  const label = slideNumber === undefined ? undefined : t('slide.label', { number: formatSlideNumber(slideNumber) })

  let problem: Problem = null
  if (gates.pptRender !== null) problem = 'disabled'
  else if (path === null) problem = 'missing'
  else if (failedPath === path) problem = 'failed'

  const reason =
    problem === 'disabled'
      ? gates.pptRender
      : problem === 'missing'
        ? t('slide.notRendered')
        : problem === 'failed'
          ? t('slide.loadFailed')
          : null

  return (
    <figure className={`flex flex-col gap-1 ${className}`}>
      {problem === null && path !== null ? (
        <img
          src={attachmentFileUrl(path)}
          alt={alt ?? label ?? ''}
          loading="lazy"
          className="w-full rounded-md border border-border bg-surface-alt object-contain"
          onError={() => setFailedPath(path)}
        />
      ) : (
        <div className="flex flex-col gap-2 rounded-md border border-dashed border-border bg-surface-alt p-3">
          <p className="flex items-center gap-1.5 text-xs text-muted" role="note">
            <ImageOff size={14} aria-hidden="true" />
            {reason}
          </p>
          {text !== undefined && text !== null && text !== '' && (
            <div>
              <p className="text-xs font-medium text-muted">{t('slide.text')}</p>
              <p className="mt-1 text-sm whitespace-pre-wrap text-fg">{text}</p>
            </div>
          )}
        </div>
      )}
      {label !== undefined && <figcaption className="text-xs text-muted">{label}</figcaption>}
    </figure>
  )
}
