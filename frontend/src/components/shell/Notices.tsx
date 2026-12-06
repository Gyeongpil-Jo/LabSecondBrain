import { X } from 'lucide-react'
import { useEffect } from 'react'
import { iconButtonClass, toneClass } from '@/components/common/styles'
import { useT } from '@/i18n'
import { dismissNotice, useUi, type Notice } from '@/lib/store'

/** Non-critical notices close themselves after this long; critical ones wait for the user. */
export const NOTICE_TIMEOUT_MS = 6_000

function NoticeItem({ notice }: { notice: Notice }) {
  const t = useT()
  useEffect(() => {
    if (notice.tone === 'critical') return
    const timer = setTimeout(() => dismissNotice(notice.id), NOTICE_TIMEOUT_MS)
    return () => clearTimeout(timer)
  }, [notice.id, notice.tone])
  return (
    <li
      role={notice.tone === 'critical' ? 'alert' : undefined}
      className={`flex items-start gap-2 rounded-md border px-3 py-2 text-sm shadow-md ${toneClass[notice.tone]}`}
    >
      <span className="min-w-0 flex-1">{notice.text}</span>
      <button
        type="button"
        className={`${iconButtonClass} size-6`}
        aria-label={t('common.dismiss')}
        onClick={() => dismissNotice(notice.id)}
      >
        <X size={12} aria-hidden="true" />
      </button>
    </li>
  )
}

/** Transient messages from pushNotice(), bottom right. */
export function Notices() {
  const t = useT()
  const notices = useUi((state) => state.notices)
  return (
    <section
      aria-label={t('shell.notices')}
      aria-live="polite"
      className="pointer-events-none fixed right-4 bottom-4 z-[60]"
    >
      <ul className="pointer-events-auto flex w-96 max-w-[90vw] flex-col gap-2">
        {notices.map((notice) => (
          <NoticeItem key={notice.id} notice={notice} />
        ))}
      </ul>
    </section>
  )
}
