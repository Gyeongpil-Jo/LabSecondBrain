import { Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { buttonClass } from '@/components/common/styles'
import { useT } from '@/i18n'

const COPIED_MS = 1_500

/** Copies `text` with navigator.clipboard.writeText (06 6.8). */
export function CopyButton({ text, label }: { text: string; label?: string }) {
  const t = useT()
  const [copied, setCopied] = useState(false)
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
    <button type="button" className={`${buttonClass.ghost} px-2 py-1 text-xs`} aria-label={label} onClick={copy}>
      {copied ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
      {copied ? t('settings.copied') : t('settings.copy')}
    </button>
  )
}
