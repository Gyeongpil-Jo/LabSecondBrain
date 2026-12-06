import {
  Bot,
  ClipboardCheck,
  GitFork,
  LayoutDashboard,
  NotebookPen,
  Settings,
  Table2,
  type LucideIcon,
} from 'lucide-react'
import { NavLink } from 'react-router'
import { useT, type MessageKey } from '@/i18n'

export type NavItem = { path: string; labelKey: Extract<MessageKey, `nav.${string}`>; icon: LucideIcon }

/** The seven screens of 06 2.1 in navigation order. */
export const NAV_ITEMS: readonly NavItem[] = [
  { path: '/', labelKey: 'nav.overview', icon: LayoutDashboard },
  { path: '/workspace', labelKey: 'nav.workspace', icon: NotebookPen },
  { path: '/approvals', labelKey: 'nav.approvals', icon: ClipboardCheck },
  { path: '/tables', labelKey: 'nav.tables', icon: Table2 },
  { path: '/lineage', labelKey: 'nav.lineage', icon: GitFork },
  { path: '/assistant', labelKey: 'nav.assistant', icon: Bot },
  { path: '/settings', labelKey: 'nav.settings', icon: Settings },
]

/** Left navigation with the app name and the seven screens. */
export function NavRail() {
  const t = useT()
  return (
    <nav
      aria-label={t('nav.label')}
      className="flex w-52 shrink-0 flex-col gap-0.5 border-r border-border bg-surface-alt p-2"
    >
      <div className="px-2 pt-1 pb-3 text-sm font-semibold tracking-tight text-fg">{t('app.title')}</div>
      {NAV_ITEMS.map((item) => (
        <NavLink
          key={item.path}
          to={item.path}
          end={item.path === '/'}
          className={({ isActive }) =>
            `flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors ${
              isActive
                ? 'bg-surface font-medium text-fg ring-1 ring-border'
                : 'text-muted hover:bg-surface hover:text-fg'
            }`
          }
        >
          <item.icon size={16} aria-hidden="true" />
          {t(item.labelKey)}
        </NavLink>
      ))}
    </nav>
  )
}
