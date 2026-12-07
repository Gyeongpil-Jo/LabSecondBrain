// Tables screen (06 6.5, 9): a type selector with the entity table, and one
// tab per cross-query preset. URL: /tables?type=<type> or ?preset=<id> (06 2.1).

import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router'
import { keys } from '@/api/keys'
import { listPresets, listTableTypes } from '@/api/tables'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { inputClass, linkClass } from '@/components/common/styles'
import { Tabs, type TabItem } from '@/components/common/Tabs'
import { PROFILE_SETTINGS_URL } from '@/components/shell/StatusBanner'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { EntityTable } from '@/components/tables/EntityTable'
import { PresetPanel } from '@/components/tables/PresetPanel'
import { localize, useLanguage, useT } from '@/i18n'
import { routeFilters } from '@/lib/columns'

const TYPES_TAB = 'types'
const PRESET_PREFIX = 'preset:'

export function Component() {
  const t = useT()
  const language = useLanguage()
  const gates = useFeatureGates()
  const [params, setParams] = useSearchParams()
  // 06 6.3: the Overview KPI cards open a type with filters passed as router state.
  const location = useLocation()
  const initialFilters = useMemo(() => routeFilters(location.state), [location.state])

  const types = useQuery({ queryKey: keys.tableTypes(), queryFn: ({ signal }) => listTableTypes(signal) })
  // Without an active profile the preset route is 409 no_active_profile: show the 2.4 notice instead (06 6.5).
  const presets = useQuery({
    queryKey: keys.presets(),
    queryFn: ({ signal }) => listPresets(signal),
    enabled: gates.presets === null,
  })
  const presetItems = gates.presets === null ? (presets.data?.items ?? []) : []

  const presetParam = params.get('preset')
  const activePreset = presetItems.find((item) => item.id === presetParam)
  const tab = activePreset !== undefined ? `${PRESET_PREFIX}${activePreset.id}` : TYPES_TAB

  const typeItems = types.data?.items ?? []
  const typeParam = params.get('type')
  const selectedType = typeItems.find((item) => item.type === typeParam) ?? typeItems[0]

  const tabItems: TabItem[] = [
    { id: TYPES_TAB, label: t('tables.typesTab') },
    ...presetItems.map((item) => ({ id: `${PRESET_PREFIX}${item.id}`, label: localize(item.title, language) })),
  ]

  const changeTab = (id: string): void => {
    if (id.startsWith(PRESET_PREFIX)) setParams({ preset: id.slice(PRESET_PREFIX.length) })
    else setParams(selectedType === undefined ? {} : { type: selectedType.type })
  }

  return (
    <section className="flex min-h-0 flex-col gap-4 p-6">
      <h1 className="text-xl font-semibold">{t('tables.title')}</h1>
      {gates.presets !== null && (
        <p className="text-sm text-muted">
          {t('tables.presetsOff', { reason: gates.presets })}{' '}
          <Link to={PROFILE_SETTINGS_URL} className={linkClass}>
            {t('tables.openProfiles')}
          </Link>
        </p>
      )}
      {presets.isError && <ErrorPanel error={presets.error} onRetry={() => void presets.refetch()} />}
      <Tabs label={t('tables.tabsLabel')} items={tabItems} value={tab} onChange={changeTab} panelClassName="pt-4">
        {activePreset !== undefined ? (
          <PresetPanel key={activePreset.id} preset={activePreset} />
        ) : types.isPending ? (
          <p className="text-sm text-muted">{t('common.loading')}</p>
        ) : types.isError ? (
          <ErrorPanel error={types.error} onRetry={() => void types.refetch()} />
        ) : selectedType === undefined ? (
          <EmptyState title={t('tables.noTypes')} />
        ) : (
          <div className="flex min-h-0 flex-col gap-3">
            <label className="flex items-center gap-2 text-sm">
              <span className="font-medium">{t('tables.typeSelect')}</span>
              <select
                className={`${inputClass} w-auto`}
                value={selectedType.type}
                onChange={(event) => setParams({ type: event.target.value })}
              >
                {typeItems.map((item) => (
                  <option key={item.type} value={item.type}>
                    {t('tables.typeOption', {
                      label:
                        item.label === null
                          ? `${item.type} · ${t('tables.undeclared')}`
                          : localize(item.label, language),
                      count: item.count,
                    })}
                  </option>
                ))}
              </select>
            </label>
            <EntityTable
              key={selectedType.type}
              type={selectedType.type}
              profileId={selectedType.profile_id}
              initialFilters={initialFilters}
            />
          </div>
        )}
      </Tabs>
    </section>
  )
}
