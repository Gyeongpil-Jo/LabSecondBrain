// Route table of 06 2.1: one shell route with seven lazy pages. Each page
// module exports `Component`; HydrateFallback paints while the first page chunk
// loads (without it the first paint is an empty #root).

import { createBrowserRouter, Link, type RouteObject } from 'react-router'
import { EmptyState } from '@/components/common/EmptyState'
import { buttonClass } from '@/components/common/styles'
import { AppShell, ShellLoading } from '@/components/shell/AppShell'
import { useT } from '@/i18n'

/** Unknown paths render inside the shell. */
export function NotFound() {
  const t = useT()
  return (
    <section className="mx-auto flex max-w-xl flex-col items-center gap-2 p-10 text-center">
      <h1 className="text-xl font-semibold">{t('notFound.title')}</h1>
      <EmptyState title={t('notFound.description')} />
      <Link to="/" className={buttonClass.secondary}>
        {t('notFound.back')}
      </Link>
    </section>
  )
}

export const routes: RouteObject[] = [
  {
    path: '/',
    Component: AppShell,
    HydrateFallback: ShellLoading,
    children: [
      { index: true, lazy: () => import('@/pages/Overview') },
      { path: 'workspace', lazy: () => import('@/pages/Workspace') },
      { path: 'approvals', lazy: () => import('@/pages/Approvals') },
      { path: 'tables', lazy: () => import('@/pages/Tables') },
      { path: 'lineage', lazy: () => import('@/pages/Lineage') },
      { path: 'assistant', lazy: () => import('@/pages/Assistant') },
      { path: 'settings', lazy: () => import('@/pages/Settings') },
      { path: '*', Component: NotFound },
    ],
  },
]

export function createAppRouter() {
  return createBrowserRouter(routes)
}
