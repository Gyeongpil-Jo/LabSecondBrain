import { Check, Copy, TriangleExclamationPoint } from 'lucide-react'
import { useEffect, useState } from 'react'
import { iconButtonClass } from '@/components/common/styles'
import { useT } from '@/i18n'

const COPIED_MS = 1_500

/** D-13: values written as absolute paths ('/', '~', 'X:', '\\\\') are shown as they are and warned about. */
export function isAbsolutePathValue(value: string): boolean {
  return /^(\/|~|[A-Za-z]:|\\\\)/.test(value)
}

/**
 * The host path shown for a root-relative value: the host root string exactly
 * as configured (it may be relative) joined with the value by one '/'.
 */
export function hostPath(root: string | null | undefined, value: string): string {
  if (isAbsolutePathValue(value) || root === null || root === undefined || root === '') return value
  if (/[/\\]$/.test(root)) return `${root}${value}`
  return `${root}/${value}`
}

export type PathTextProps = {
  /** The path value, e.g. a raw_path relative to the raw data root. */
  value: string
  /** Host display root, e.g. capabilities.roots.raw.host_display. Omit for vault paths. */
  root?: string | null
  /** Show a copy button (navigator.clipboard). Default true. */
  copyable?: boolean
  /** Warn when the value is an absolute path (raw_path, data_path). Default false. */
  warnAbsolute?: boolean
  className?: string
}

/** A path as monospace text with a copy button. The browser never opens it. */
export function PathText({ value, root, copyable = true, warnAbsolute = false, className = '' }: PathTextProps) {
  const t = useT()
  const [copied, setCopied] = useState(false)
  const text = hostPath(root, value)
  const absolute = warnAbsolute && isAbsolutePathValue(value)

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), COPIED_MS)
    return () => clearTimeout(timer)
  }, [copied])

  const copy = (): void => {
    const clipboard = typeof navigator === 'undefined' ? undefined : navigator.clipboard
    if (clipboard === undefined) return
    void clipboard.writeText(text).then(() => setCopied(true))
  }

  return (
    <span className={`inline-flex max-w-full flex-col gap-0.5 ${className}`}>
      <span className="inline-flex max-w-full items-center gap-1">
        <code className="min-w-0 truncate font-mono text-xs text-fg" title={text}>
          {text}
        </code>
        {copyable && (
          <button
            type="button"
            className={`${iconButtonClass} size-6`}
            aria-label={copied ? t('common.copied') : t('path.copy')}
            onClick={copy}
          >
            {copied ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
          </button>
        )}
      </span>
      {absolute && (
        <span className="inline-flex items-center gap-1 text-xs text-warning">
          <TriangleExclamationPoint size={12} aria-hidden="true" />
          {t('path.absoluteWarning')}
        </span>
      )}
    </span>
  )
}
