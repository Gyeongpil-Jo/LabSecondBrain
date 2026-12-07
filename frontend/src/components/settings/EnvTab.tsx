import { useQuery } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { getSettings } from '@/api/system'
import type { Settings } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { inputClass } from '@/components/common/styles'
import { useCapabilities } from '@/components/shell/useShellData'
import { useT, type Language, type PlainMessageKey } from '@/i18n'
import { setUi, useUi, type Theme } from '@/lib/store'

const PATH_KEYS: readonly { key: keyof Settings['paths']; label: PlainMessageKey }[] = [
  { key: 'vault', label: 'settings.pathVault' },
  { key: 'raw', label: 'settings.pathRaw' },
  { key: 'ppt_watch', label: 'settings.pathPptWatch' },
  { key: 'user_profiles', label: 'settings.pathUserProfiles' },
]

const TOOL_KEYS: readonly { key: 'knap' | 'clip_bridge' | 'ppt_render'; label: PlainMessageKey }[] = [
  { key: 'knap', label: 'settings.toolKnap' },
  { key: 'clip_bridge', label: 'settings.toolClip' },
  { key: 'ppt_render', label: 'settings.toolPptRender' },
]

const THEMES: readonly { value: Theme; label: PlainMessageKey }[] = [
  { value: 'light', label: 'settings.themeLight' },
  { value: 'dark', label: 'settings.themeDark' },
  { value: 'system', label: 'settings.themeSystem' },
]

/** 06 6.8 environment tab: server settings, host folders as given (D-13), tools, theme and language. */
export function EnvTab() {
  const t = useT()
  const settings = useQuery({ queryKey: keys.settings(), queryFn: ({ signal }) => getSettings(signal) })
  const capabilities = useCapabilities()
  const theme = useUi((state) => state.theme)
  const language = useUi((state) => state.language)
  const caps = capabilities.data
  return (
    <div className="flex flex-col gap-6 text-sm">
      <section aria-labelledby="settings-appearance" className="flex flex-col gap-2">
        <h3 id="settings-appearance" className="text-base font-semibold">
          {t('settings.appearance')}
        </h3>
        <div className="flex flex-wrap gap-4">
          <label className="flex items-center gap-2">
            {t('settings.theme')}
            <select
              className={`${inputClass} w-36`}
              value={theme}
              onChange={(event) => setUi({ theme: event.target.value as Theme })}
            >
              {THEMES.map((item) => (
                <option key={item.value} value={item.value}>
                  {t(item.label)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2">
            {t('settings.language')}
            <select
              className={`${inputClass} w-36`}
              value={language}
              onChange={(event) => setUi({ language: event.target.value as Language })}
            >
              <option value="ko">한국어</option>
              <option value="en">English</option>
            </select>
          </label>
        </div>
      </section>

      {settings.isPending && <p className="text-muted">{t('common.loading')}</p>}
      {settings.isError && <ErrorPanel error={settings.error} onRetry={() => void settings.refetch()} />}
      {settings.isSuccess && (
        <>
          <section aria-labelledby="settings-server" className="flex flex-col gap-2">
            <h3 id="settings-server" className="text-base font-semibold">
              {t('settings.envSection')}
            </h3>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
              <dt className="text-muted">{t('settings.envTz')}</dt>
              <dd className="font-mono text-xs">{settings.data.env.tz}</dd>
              <dt className="text-muted">{t('settings.envWatch')}</dt>
              <dd className="font-mono text-xs">{settings.data.env.watch_mode}</dd>
              <dt className="text-muted">{t('settings.envHosts')}</dt>
              <dd className="font-mono text-xs">{settings.data.env.allowed_hosts.join(', ')}</dd>
              {caps !== undefined && (
                <>
                  <dt className="text-muted">{t('settings.envVersion')}</dt>
                  <dd className="font-mono text-xs">{caps.version}</dd>
                  <dt className="text-muted">{t('settings.envDev')}</dt>
                  <dd>{caps.dev ? t('settings.yes') : t('settings.no')}</dd>
                </>
              )}
            </dl>
          </section>
          <section aria-labelledby="settings-paths" className="flex flex-col gap-2">
            <h3 id="settings-paths" className="text-base font-semibold">
              {t('settings.pathsSection')}
            </h3>
            <p className="text-xs text-muted">{t('settings.pathsHint')}</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
              {PATH_KEYS.map((item) => {
                const value = settings.data.paths[item.key]
                return (
                  <div key={item.key} className="contents">
                    <dt className="text-muted">{t(item.label)}</dt>
                    <dd className="font-mono text-xs" data-path-key={item.key}>
                      {value ?? t('settings.notSet')}
                    </dd>
                  </div>
                )
              })}
            </dl>
          </section>
        </>
      )}

      {caps !== undefined && (
        <section aria-labelledby="settings-tools" className="flex flex-col gap-2">
          <h3 id="settings-tools" className="text-base font-semibold">
            {t('settings.toolsSection')}
          </h3>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            {TOOL_KEYS.map((item) => {
              const available = caps.tools[item.key]
              const reason = caps.tools.reasons[item.key]
              return (
                <div key={item.key} className="contents">
                  <dt className="text-muted">{t(item.label)}</dt>
                  <dd className={available ? 'text-success' : 'text-critical'}>
                    {available ? t('settings.available') : t('settings.unavailable')}
                    {!available && reason !== undefined && <span className="ml-2 text-muted">{reason}</span>}
                  </dd>
                </div>
              )
            })}
            <dt className="text-muted">{t('settings.rootRaw')}</dt>
            <dd>{caps.roots.raw.mounted ? t('settings.mounted') : t('settings.notMounted')}</dd>
            <dt className="text-muted">{t('settings.rootPptWatch')}</dt>
            <dd>{caps.roots.ppt_watch.mounted ? t('settings.mounted') : t('settings.notMounted')}</dd>
          </dl>
        </section>
      )}
    </div>
  )
}
