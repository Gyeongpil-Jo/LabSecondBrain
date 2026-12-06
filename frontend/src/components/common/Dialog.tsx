import { X } from 'lucide-react'
import { useId, useRef, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { iconButtonClass } from '@/components/common/styles'
import { useModalFocus } from '@/components/common/useModalFocus'
import { useT } from '@/i18n'

const SIZE_CLASS = {
  sm: 'max-w-sm',
  md: 'max-w-lg',
  lg: 'max-w-3xl',
  xl: 'max-w-6xl',
} as const

export type DialogProps = {
  open: boolean
  onClose: () => void
  title: ReactNode
  description?: ReactNode
  children?: ReactNode
  /** Buttons at the bottom, right-aligned. */
  footer?: ReactNode
  size?: keyof typeof SIZE_CLASS
  /** Element focused when the dialog opens; default is the first focusable element. */
  initialFocusRef?: RefObject<HTMLElement | null>
  /** Close when the backdrop is clicked. Default true; Escape always closes. */
  closeOnBackdrop?: boolean
  className?: string
}

/** Modal dialog: portal, backdrop, focus trap, Escape to close, focus returns to the opener. */
export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = 'md',
  initialFocusRef,
  closeOnBackdrop = true,
  className = '',
}: DialogProps) {
  const t = useT()
  const panel = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const descriptionId = useId()
  const { onKeyDown } = useModalFocus(open, panel, onClose, initialFocusRef)
  if (!open) return null

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto p-4 pt-[10vh]">
      <div
        className="fixed inset-0 bg-fg/30"
        aria-hidden="true"
        onClick={closeOnBackdrop ? onClose : undefined}
        data-testid="dialog-backdrop"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description === undefined ? undefined : descriptionId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
        className={`relative flex max-h-[80vh] w-full flex-col rounded-lg border border-border bg-surface text-fg shadow-lg ${SIZE_CLASS[size]} ${className}`}
      >
        <div className="flex items-start gap-3 border-b border-border px-5 py-3">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-base font-semibold">
              {title}
            </h2>
            {description !== undefined && (
              <p id={descriptionId} className="mt-0.5 text-sm text-muted">
                {description}
              </p>
            )}
          </div>
          <button type="button" className={iconButtonClass} aria-label={t('common.close')} onClick={onClose}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto px-5 py-4">{children}</div>
        {footer !== undefined && (
          <div className="flex justify-end gap-2 border-t border-border px-5 py-3">{footer}</div>
        )}
      </div>
    </div>,
    document.body,
  )
}
