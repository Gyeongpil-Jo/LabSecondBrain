import { useSearchParams } from 'react-router'
import { Tabs } from '@/components/common/Tabs'
import { ClaudeTab } from '@/components/settings/ClaudeTab'
import { EnvTab } from '@/components/settings/EnvTab'
import { GitTab } from '@/components/settings/GitTab'
import { GuardrailsTab } from '@/components/settings/GuardrailsTab'
import { ProfilesTab } from '@/components/settings/ProfilesTab'
import { useT, type PlainMessageKey } from '@/i18n'

/** 06 2.1: `?tab=` values; anything else shows the profiles tab. */
export const SETTINGS_TABS = ['profiles', 'guardrails', 'git', 'claude', 'env'] as const
export type SettingsTab = (typeof SETTINGS_TABS)[number]

const TAB_LABELS: Readonly<Record<SettingsTab, PlainMessageKey>> = {
  profiles: 'settings.tabProfiles',
  guardrails: 'settings.tabGuardrails',
  git: 'settings.tabGit',
  claude: 'settings.tabClaude',
  env: 'settings.tabEnv',
}

export function settingsTabOf(value: string | null): SettingsTab {
  return (SETTINGS_TABS as readonly string[]).includes(value ?? '') ? (value as SettingsTab) : 'profiles'
}

/** 06 6.8: profiles, guardrails, Git, Claude and MCP, environment. The tab and profile live in the URL. */
export function Component() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const tab = settingsTabOf(params.get('tab'))
  const profile = params.get('profile')

  const update = (next: { tab?: SettingsTab; profile?: string | null }): void => {
    setParams((current) => {
      const result = new URLSearchParams(current)
      if (next.tab !== undefined) result.set('tab', next.tab)
      if (next.profile === null) result.delete('profile')
      else if (next.profile !== undefined) result.set('profile', next.profile)
      return result
    })
  }

  return (
    <section className="flex flex-col gap-4 p-6">
      <h1 className="text-xl font-semibold">{t('settings.title')}</h1>
      <Tabs
        label={t('settings.tabsLabel')}
        items={SETTINGS_TABS.map((id) => ({ id, label: t(TAB_LABELS[id]) }))}
        value={tab}
        onChange={(id) => update({ tab: settingsTabOf(id) })}
        panelClassName="pt-4"
      >
        {tab === 'profiles' && (
          <ProfilesTab selected={profile} onSelect={(id) => update({ tab: 'profiles', profile: id })} />
        )}
        {tab === 'guardrails' && <GuardrailsTab />}
        {tab === 'git' && <GitTab />}
        {tab === 'claude' && <ClaudeTab />}
        {tab === 'env' && <EnvTab />}
      </Tabs>
    </section>
  )
}
