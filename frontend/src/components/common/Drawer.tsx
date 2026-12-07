import { X } from 'lucide-react'
import { useId, useRef, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { iconButtonClass } from '@/components/common/styles'
import { useModalFocus } from '@/components/common/useModalFocus'
import { useT } from '@/i18n'

const WIDTH_CLASS = {
  sm: 'w-80',
  md: 'w-[28rem]',
  lg: 'w-[40rem]',
} as const

export type DrawerProps = {
  open: boolean
  onClose: () => void
  title: ReactNode
  children?: ReactNode
  /** Actions next to the title. */
  actions?: ReactNode
  side?: 'right' | 'left'
  width?: keyof typeof WIDTH_CLASS
  initialFocusRef?: RefObject<HTMLElement | null>
  className?: string
}

/** Side panel over the page: same focus rules as Dialog (trap, Escape, focus returns). */
export function Drawer({
  open,
  onClose,
  title,
  children,
  actions,
  side = 'right',
  width = 'md',
  initialFocusRef,
  className = '',
}: DrawerProps) {
  const t = useT()
  const panel = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const { onKeyDown } = useModalFocus(open, panel, onClose, initialFocusRef)
  if (!open) return null

  const edge = side === 'right' ? 'right-0 border-l' : 'left-0 border-r'
  return createPortal(
    <div className="fixed inset-0 z-40">
      <div className="fixed inset-0 bg-fg/20" aria-hidden="true" onClick={onClose} data-testid="drawer-backdrop" />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
        className={`fixed top-0 bottom-0 flex max-w-full flex-col border-border bg-surface text-fg shadow-lg ${edge} ${WIDTH_CLASS[width]} ${className}`}
      >
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <h2 id={titleId} className="min-w-0 flex-1 truncate text-base font-semibold">
            {title}
          </h2>
          {actions}
          <button type="button" className={iconButtonClass} aria-label={t('common.close')} onClick={onClose}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">{children}</div>
      </div>
    </div>,
    document.body,
  )
}
