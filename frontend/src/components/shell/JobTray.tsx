import { useQuery, type QueryClient } from '@tanstack/react-query'
import { Activity, LoaderCircle, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { keys } from '@/api/keys'
import { listJobs } from '@/api/system'
import type { Job, JobKind, JobState, ListPage } from '@/api/types'
import { Drawer } from '@/components/common/Drawer'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, iconButtonClass } from '@/components/common/styles'
import { codeMessage, translate, useLanguage, useT, type Language, type MessageKey } from '@/i18n'
import { pushNotice, setUi } from '@/lib/store'

const KIND_LABEL: Readonly<Record<JobKind, Extract<MessageKey, `jobs.kind${string}`>>> = {
  analyze: 'jobs.kindAnalyze',
  ppt_import: 'jobs.kindPptImport',
  ppt_rescan: 'jobs.kindPptRescan',
  knowledge_sync: 'jobs.kindKnowledgeSync',
  track_b: 'jobs.kindTrackB',
  vault_audit: 'jobs.kindVaultAudit',
  analysis_scan: 'jobs.kindAnalysisScan',
}

const STATE_LABEL: Readonly<Record<JobState, Extract<MessageKey, `jobs.state${string}`>>> = {
  queued: 'jobs.stateQueued',
  running: 'jobs.stateRunning',
  succeeded: 'jobs.stateSucceeded',
  failed: 'jobs.stateFailed',
  suspended: 'jobs.stateSuspended',
}

const STATE_CLASS: Readonly<Record<JobState, string>> = {
  queued: 'text-muted',
  running: 'text-accent',
  succeeded: 'text-success',
  failed: 'text-critical',
  suspended: 'text-warning',
}

/** How many finished jobs the tray lists. */
const RECENT_LIMIT = 20

export function jobKindLabel(language: Language, kind: JobKind): string {
  const key = KIND_LABEL[kind]
  return key === undefined ? kind : translate(language, key)
}

export function jobStateLabel(language: Language, state: JobState): string {
  return translate(language, STATE_LABEL[state])
}

export function isActiveJob(job: Job): boolean {
  return job.state === 'queued' || job.state === 'running'
}

/** The notice for a job that ended as failed or suspended (06 2.3: the text comes from `error.code`). */
export function settledJobNotice(language: Language, job: Job): { tone: 'critical' | 'warning'; text: string } | null {
  if (job.state !== 'failed' && job.state !== 'suspended') return null
  const kind = jobKindLabel(language, job.kind)
  const reason = codeMessage(language, 'error', job.error?.code ?? 'internal')
  return job.state === 'failed'
    ? { tone: 'critical', text: translate(language, 'jobs.failed', { kind, reason }) }
    : { tone: 'warning', text: translate(language, 'jobs.suspended', { kind, reason }) }
}

/** Announces a failed or suspended job; used as useServerEvents' onJobSettled. */
export function announceSettledJob(language: Language, job: Job): void {
  const notice = settledJobNotice(language, job)
  if (notice !== null) pushNotice(notice.tone, notice.text)
}

/**
 * Puts a job returned by a 202 response into the tray's cache (06 6.3) and says
 * so; a deduplicated job gets "already queued". job.updated keeps it current.
 */
export function trackJob(client: QueryClient, job: Job, language: Language): void {
  for (const query of client.getQueryCache().findAll({ queryKey: ['jobs', 'list'] })) {
    const page = query.state.data as ListPage<Job> | undefined
    if (page === undefined) continue
    const present = page.items.some((item) => item.id === job.id)
    const items = present ? page.items.map((item) => (item.id === job.id ? job : item)) : [job, ...page.items]
    client.setQueryData(query.queryKey, { ...page, items, total: present ? page.total : page.total + 1 })
  }
  if (client.getQueryData(keys.jobs()) === undefined) {
    void client.invalidateQueries({ queryKey: keys.jobs() })
  }
  pushNotice(
    'info',
    job.deduplicated
      ? translate(language, 'jobs.deduplicated')
      : translate(language, 'jobs.started', { kind: jobKindLabel(language, job.kind) }),
  )
}

function formatTime(language: Language, iso: string | null): string {
  if (iso === null) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'short' }).format(date)
}

export function JobRow({ job }: { job: Job }) {
  const t = useT()
  const language = useLanguage()
  const finished = !isActiveJob(job)
  const message = job.error === null ? null : codeMessage(language, 'error', job.error.code)
  return (
    <li className="flex flex-col gap-1 border-b border-border px-4 py-2.5 text-sm" data-job-id={job.id}>
      <div className="flex items-center gap-2">
        {job.state === 'running' && <LoaderCircle size={14} className="animate-spin text-accent" aria-hidden="true" />}
        <span className="font-medium">{jobKindLabel(language, job.kind)}</span>
        <span className={`text-xs ${STATE_CLASS[job.state]}`}>{jobStateLabel(language, job.state)}</span>
        <span className="ml-auto text-xs text-muted">{formatTime(language, job.finished_at ?? job.created_at)}</span>
      </div>
      {job.key !== '' && <code className="truncate font-mono text-xs text-muted">{job.key}</code>}
      {message !== null && <p className="text-xs text-critical">{message}</p>}
      {finished &&
        job.batch_ids.map((batchId) => (
          <button
            key={batchId}
            type="button"
            className={`${buttonClass.ghost} self-start px-2 py-0.5 text-xs`}
            onClick={() => setUi({ modal: { kind: 'rollbackPreview', batchId } })}
          >
            <Undo2 size={12} aria-hidden="true" />
            {t('jobs.rollbackPreview')}
          </button>
        ))}
    </li>
  )
}

/** Header button and drawer with running and recently finished jobs (06 2.4). */
export function JobTray() {
  const t = useT()
  const [open, setOpen] = useState(false)
  const jobs = useQuery({ queryKey: keys.jobs(), queryFn: ({ signal }) => listJobs({}, signal) })
  const items = jobs.data?.items ?? []
  const active = items.filter(isActiveJob)
  const recent = items.filter((job) => !isActiveJob(job)).slice(0, RECENT_LIMIT)

  return (
    <>
      <button
        type="button"
        className={`${iconButtonClass} relative w-auto gap-1 px-2`}
        aria-label={t('jobs.button', { count: active.length })}
        onClick={() => setOpen(true)}
      >
        {active.length > 0 ? (
          <LoaderCircle size={16} className="animate-spin text-accent" aria-hidden="true" />
        ) : (
          <Activity size={16} aria-hidden="true" />
        )}
        {active.length > 0 && <span className="text-xs text-fg">{active.length}</span>}
      </button>
      <Drawer open={open} onClose={() => setOpen(false)} title={t('jobs.title')}>
        {jobs.isError && <ErrorPanel className="m-4" error={jobs.error} onRetry={() => void jobs.refetch()} />}
        {jobs.isSuccess && items.length === 0 && <EmptyState title={t('jobs.empty')} />}
        {active.length > 0 && (
          <section aria-label={t('jobs.active')}>
            <h3 className="px-4 pt-3 pb-1 text-xs font-medium text-muted">{t('jobs.active')}</h3>
            <ul>
              {active.map((job) => (
                <JobRow key={job.id} job={job} />
              ))}
            </ul>
          </section>
        )}
        {recent.length > 0 && (
          <section aria-label={t('jobs.recent')}>
            <h3 className="px-4 pt-3 pb-1 text-xs font-medium text-muted">{t('jobs.recent')}</h3>
            <ul>
              {recent.map((job) => (
                <JobRow key={job.id} job={job} />
              ))}
            </ul>
          </section>
        )}
      </Drawer>
    </>
  )
}
