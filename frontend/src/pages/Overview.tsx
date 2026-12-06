import { AuditActions } from '@/components/overview/AuditActions'
import { AuditReports } from '@/components/overview/AuditReports'
import { KpiCards } from '@/components/overview/KpiCards'
import { SnapshotList } from '@/components/overview/SnapshotList'
import { NotificationList } from '@/components/shell/NotificationCenter'
import { useT } from '@/i18n'

/** 06 6.3: KPI cards, audit and PPT actions, Git snapshots with rollback, reports and open notifications. */
export function Component() {
  const t = useT()
  return (
    <section className="flex flex-col gap-6 p-6">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">{t('overview.title')}</h1>
        <AuditActions />
      </header>
      <KpiCards />
      <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
        <section aria-labelledby="overview-snapshots" className="flex min-w-0 flex-col gap-2">
          <h2 id="overview-snapshots" className="text-base font-semibold">
            {t('overview.snapshots')}
          </h2>
          <SnapshotList />
        </section>
        <div className="flex min-w-0 flex-col gap-6">
          <section aria-labelledby="overview-reports" className="flex flex-col gap-2">
            <h2 id="overview-reports" className="text-base font-semibold">
              {t('overview.reports')}
            </h2>
            <AuditReports />
          </section>
          <section aria-labelledby="overview-notifications" className="flex flex-col gap-2">
            <h2 id="overview-notifications" className="text-base font-semibold">
              {t('overview.notifications')}
            </h2>
            <NotificationList limit={5} className="rounded-md border border-border" />
          </section>
        </div>
      </div>
    </section>
  )
}
