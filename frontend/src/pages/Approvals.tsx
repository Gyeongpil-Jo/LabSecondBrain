import { EmptyState } from '@/components/common/EmptyState'
import { useT } from '@/i18n'

/** Placeholder until the Approvals screen of 06 chapter 6 is built. */
export function Component() {
  const t = useT()
  return (
    <section className="flex flex-col gap-4 p-6">
      <h1 className="text-xl font-semibold">{t('nav.approvals')}</h1>
      <EmptyState title={t('pages.placeholder')} />
    </section>
  )
}
