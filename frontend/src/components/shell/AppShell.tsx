import { useQuery } from '@tanstack/react-query'
import { Languages, LoaderCircle, Moon, Search, Sun } from 'lucide-react'
import { Outlet } from 'react-router'
import { useServerEvents } from '@/api/events'
import { keys } from '@/api/keys'
import { getSettings } from '@/api/system'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { PathText } from '@/components/common/PathText'
import { iconButtonClass } from '@/components/common/styles'
import { AdoptionGate } from '@/components/shell/AdoptionGate'
import { CommandPalette, isMacPlatform } from '@/components/shell/CommandPalette'
import { announceSettledJob, JobTray } from '@/components/shell/JobTray'
import { ModalHost } from '@/components/shell/ModalHost'
import { NavRail } from '@/components/shell/NavRail'
import { Notices } from '@/components/shell/Notices'
import { NotificationCenter } from '@/components/shell/NotificationCenter'
import { StatusBanner } from '@/components/shell/StatusBanner'
import { useCapabilities, useStatus } from '@/components/shell/useShellData'
import { getUi, resolveTheme, setUi, toggleLanguage, toggleTheme, useUi } from '@/lib/store'
import { translate, useLanguage, useT, type Language, type MessageKey } from '@/i18n'

/** The only full-screen spinner: the first status request (06 6.1). */
export function ShellLoading() {
  const t = useT()
  return (
    <div role="status" aria-busy="true" className="flex h-full items-center justify-center gap-2 text-sm text-muted">
      <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />
      {t('app.loading')}
    </div>
  )
}

type UnavailableReasonKey = Extract<MessageKey, `vaultUnavailable.reason.${string}`>
const UNAVAILABLE_REASON: Readonly<Record<string, UnavailableReasonKey>> = {
  seed_source_missing: 'vaultUnavailable.reason.seedSourceMissing',
  seed_profile_mismatch: 'vaultUnavailable.reason.seedProfileMismatch',
}

/** The message for a first-run seeding `status.reason` (02 8.3), or null for the other reasons. */
export function vaultUnavailableReasonText(language: Language, reason: string | null): string | null {
  if (reason === null || !Object.hasOwn(UNAVAILABLE_REASON, reason)) return null
  const key = UNAVAILABLE_REASON[reason]
  return key === undefined ? null : translate(language, key)
}

/** status.vault is unavailable: full-screen error with the configured vault path (06 2.4). */
export function VaultUnavailable({ reason }: { reason: string | null }) {
  const t = useT()
  const language = useLanguage()
  const settings = useQuery({ queryKey: keys.settings(), queryFn: ({ signal }) => getSettings(signal) })
  const vaultPath = settings.data?.paths.vault ?? null
  const description = vaultUnavailableReasonText(language, reason) ?? t('vaultUnavailable.description')
  return (
    <main className="mx-auto flex max-w-xl flex-col gap-3 p-10">
      <h1 className="text-xl font-semibold text-critical">{t('vaultUnavailable.title')}</h1>
      <p className="text-sm text-fg">{description}</p>
      {vaultPath !== null && (
        <p className="flex items-center gap-2 text-sm text-muted">
          <span>{t('vaultUnavailable.pathLabel')}</span>
          <PathText value={vaultPath} />
        </p>
      )}
    </main>
  )
}

function HeaderControls() {
  const t = useT()
  const theme = useUi((state) => state.theme)
  const dark = resolveTheme(theme) === 'dark'
  return (
    <>
      <button
        type="button"
        className={iconButtonClass}
        aria-label={t('shell.toggleTheme')}
        title={dark ? t('shell.themeDark') : t('shell.themeLight')}
        onClick={toggleTheme}
      >
        {dark ? <Moon size={16} aria-hidden="true" /> : <Sun size={16} aria-hidden="true" />}
      </button>
      <button
        type="button"
        className={`${iconButtonClass} w-auto gap-1 px-2 text-xs`}
        aria-label={t('shell.toggleLanguageLabel')}
        onClick={toggleLanguage}
      >
        <Languages size={16} aria-hidden="true" />
        {t('shell.toggleLanguage')}
      </button>
    </>
  )
}

/**
 * The shell route (06 2.1–2.4): reads status and capabilities first, keeps
 * /ws/events open, and shows the adoption gate, the unavailable screen or the
 * navigation, banners and page outlet.
 */
export function AppShell() {
  const t = useT()
  const status = useStatus()
  useCapabilities()
  const events = useServerEvents({ onJobSettled: (job) => announceSettledJob(getUi().language, job) })

  if (status.isPending) return <ShellLoading />
  if (status.isError) {
    return (
      <main className="mx-auto max-w-xl p-10">
        <ErrorPanel title={t('shell.statusUnavailable')} error={status.error} onRetry={() => void status.refetch()} />
      </main>
    )
  }

  const current = status.data
  if (current.vault === 'adoption_required') {
    return (
      <>
        <AdoptionGate />
        <Notices />
      </>
    )
  }
  if (current.vault === 'unavailable') return <VaultUnavailable reason={current.reason} />

  const shortcut = isMacPlatform() ? '⌘K' : 'Ctrl+K'
  return (
    <div className="flex h-full bg-surface text-fg">
      <NavRail />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-1 border-b border-border px-3">
          <button
            type="button"
            className="flex w-72 items-center gap-2 rounded-md border border-border px-2.5 py-1 text-sm text-muted hover:bg-surface-alt"
            aria-label={t('shell.openPalette')}
            onClick={() => setUi({ paletteOpen: true })}
          >
            <Search size={14} aria-hidden="true" />
            <span className="flex-1 text-left">{t('palette.placeholder')}</span>
            <kbd className="font-sans text-xs">{shortcut}</kbd>
          </button>
          <div className="ml-auto flex items-center gap-1">
            <JobTray />
            <NotificationCenter count={current.open_notifications} />
            <HeaderControls />
          </div>
        </header>
        <StatusBanner status={current} events={events} />
        <main className="min-h-0 flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>
      <CommandPalette />
      <ModalHost />
      <Notices />
    </div>
  )
}
