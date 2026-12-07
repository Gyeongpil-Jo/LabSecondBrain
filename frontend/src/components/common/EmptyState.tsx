import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { buttonClass } from '@/components/common/styles'

export type EmptyStateAction = {
  label: string
  /** In-app route; rendered as a link. */
  to?: string
  onClick?: () => void
  /** When set the action is shown disabled with this reason as its tooltip. */
  disabledReason?: string | null
}

export type EmptyStateProps = {
  /** One line saying why the area is empty (06 6.1). */
  title: string
  description?: ReactNode
  /** The one next step. */
  action?: EmptyStateAction
  icon?: LucideIcon
  className?: string
}

export function EmptyState({ title, description, action, icon: Icon, className = '' }: EmptyStateProps) {
  return (
    <div className={`flex flex-col items-center gap-2 px-6 py-10 text-center ${className}`}>
      {Icon !== undefined && <Icon size={24} className="text-muted" aria-hidden="true" />}
      <p className="text-sm font-medium text-fg">{title}</p>
      {description !== undefined && <p className="max-w-md text-sm text-muted">{description}</p>}
      {action !== undefined && <EmptyStateButton action={action} />}
    </div>
  )
}

function EmptyStateButton({ action }: { action: EmptyStateAction }) {
  const disabled = Boolean(action.disabledReason)
  if (action.to !== undefined && !disabled) {
    return (
      <Link to={action.to} className={`${buttonClass.secondary} mt-2`} onClick={action.onClick}>
        {action.label}
      </Link>
    )
  }
  return (
    <button
      type="button"
      className={`${buttonClass.secondary} mt-2`}
      disabled={disabled}
      title={action.disabledReason ?? undefined}
      onClick={action.onClick}
    >
      {action.label}
    </button>
  )
}
