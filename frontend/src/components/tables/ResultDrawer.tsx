// The row drawer of 06 9.4. Analysis-entity rows show GET
// /api/measurements/result (run history comes from the server, never from the
// note's frontmatter); other rows show their properties and a preview of the body.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, RotateCcw } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { attachmentFileUrl } from '@/api/attachments'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getMeasurementResult, reanalyzeMeasurement } from '@/api/measurements'
import { getNote } from '@/api/notes'
import type { MeasurementResult, TableRow, Waiver } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { Drawer } from '@/components/common/Drawer'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { PathText } from '@/components/common/PathText'
import { StatusBadge } from '@/components/common/StatusBadge'
import { buttonClass } from '@/components/common/styles'
import { trackJob } from '@/components/shell/JobTray'
import { blockedText, isWaiver } from '@/components/tables/analysis'
import { codeMessage, errorMessage, useLanguage, useT } from '@/i18n'
import { cellText, type AnalysisBlock, type StatusColors } from '@/lib/columns'
import { openNote, openNoteByName } from '@/nav'
import { pushNotice, setUi } from '@/lib/store'

const SECTION = 'flex flex-col gap-1.5 border-b border-border px-4 py-3 last:border-b-0'
// 06 2.1: the preview pipeline lives in its own chunk.
const MarkdownPreview = lazy(() =>
  import('@/components/markdown/MarkdownPreview').then((module) => ({ default: module.MarkdownPreview })),
)

const SECTION_TITLE = 'text-xs font-semibold tracking-wide text-muted uppercase'
const QUICKLOOK = /quicklook/i

/** quicklook plots first, otherwise the server's order (06 9.4). */
export function orderPlots(plots: MeasurementResult['plots']): MeasurementResult['plots'] {
  return [...plots].sort((a, b) => Number(QUICKLOOK.test(b.name)) - Number(QUICKLOOK.test(a.name)))
}

export type ResultDrawerProps = {
  /** The row whose drawer is open; null closes it. */
  row: TableRow | null
  onClose: () => void
  /** The active profile's analysis block. */
  analysis: AnalysisBlock | null
  /** Status colours of the analysis entity, for the state badge. */
  statusColors?: StatusColors | null
  /** Disabled reason of re-analysis (useFeatureGates().analysis). */
  analysisGate: string | null
}

export function ResultDrawer({ row, onClose, analysis, statusColors, analysisGate }: ResultDrawerProps) {
  const t = useT()
  if (row === null) return null
  const target = analysis !== null && row.type === analysis.entity
  return (
    <Drawer
      open
      onClose={onClose}
      title={t('tables.drawerTitle', { name: row.name })}
      width="lg"
      actions={
        <button type="button" className={buttonClass.secondary} onClick={() => openNote(row.path)}>
          <ExternalLink size={14} aria-hidden="true" />
          {t('tables.openNote')}
        </button>
      }
    >
      {target ? (
        <MeasurementView
          path={row.path}
          analysis={analysis}
          statusColors={statusColors ?? null}
          analysisGate={analysisGate}
        />
      ) : (
        <NoteView path={row.path} />
      )}
    </Drawer>
  )
}

function MeasurementView({
  path,
  analysis,
  statusColors,
  analysisGate,
}: {
  path: string
  analysis: AnalysisBlock
  statusColors: StatusColors | null
  analysisGate: string | null
}) {
  const t = useT()
  const language = useLanguage()
  const query = useQuery({
    queryKey: keys.measurementResult(path),
    queryFn: ({ signal }) => getMeasurementResult(path, signal),
  })

  if (query.isPending) return <p className="px-4 py-3 text-sm text-muted">{t('common.loading')}</p>
  if (query.isError) return <ErrorPanel className="m-4" error={query.error} onRetry={() => void query.refetch()} />
  const result = query.data
  const run = result.last_run
  // Null when the server could not inspect the note for a data path (measurements.py result).
  const dataPath = result.data_path
  const processed = result.state !== null && result.state !== analysis.pendingValue

  return (
    <div className="flex flex-col text-sm">
      <section className={SECTION}>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-muted">{t('tables.state')}</span>
          {result.state !== null && <StatusBadge status={result.state} color={statusColors?.[result.state]} />}
          <span className="text-muted">{t('tables.quality')}</span>
          {result.quality !== null && <StatusBadge status={result.quality} color={null} />}
          {processed && <ReanalyzeButton path={path} gate={analysisGate} />}
        </div>
        {result.quality_reasons.length > 0 && (
          <div>
            <h3 className={SECTION_TITLE}>{t('tables.qualityReasons')}</h3>
            <ul className="list-disc pl-5">
              {result.quality_reasons.map((reason, index) => (
                <li key={index}>{reason}</li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.fields')}</h3>
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-muted">
              <th className="py-0.5 font-medium">{t('tables.fieldKey')}</th>
              <th className="py-0.5 text-right font-medium">{t('tables.fieldValue')}</th>
              <th className="py-0.5 pl-2 font-medium">{t('tables.fieldUnit')}</th>
            </tr>
          </thead>
          <tbody>
            {result.fields.map((field) => (
              <tr key={field.key}>
                <td className="py-0.5 font-mono text-xs">{field.key}</td>
                <td className="py-0.5 text-right tabular-nums">{field.value ?? ''}</td>
                <td className="py-0.5 pl-2 text-muted">{field.unit ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.plots')}</h3>
        {result.plots.length === 0 ? (
          <p className="text-muted">{t('tables.noPlots')}</p>
        ) : (
          <div className="flex flex-col gap-3">
            {orderPlots(result.plots).map((plot) => (
              <figure key={plot.path} className="flex flex-col gap-1">
                <img
                  src={attachmentFileUrl(plot.path)}
                  alt={plot.name}
                  className="max-w-full rounded border border-border"
                />
                <figcaption className="text-xs text-muted">{plot.name}</figcaption>
              </figure>
            ))}
          </div>
        )}
      </section>

      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.dataPath')}</h3>
        {dataPath?.display != null ? (
          <PathText value={dataPath.display} />
        ) : (
          <p className="text-muted">{t('tables.dataPathMissing')}</p>
        )}
        {dataPath?.error != null && <p className="text-critical">{codeMessage(language, 'error', dataPath.error)}</p>}
      </section>

      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.lastRun')}</h3>
        {run === null ? (
          <p className="text-muted">{t('tables.notAnalysed')}</p>
        ) : (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
            <dt className="text-muted">{t('tables.runPlugin')}</dt>
            <dd>{run.plugin_id}</dd>
            <dt className="text-muted">{t('tables.runStarted')}</dt>
            <dd>{run.started_at}</dd>
            <dt className="text-muted">{t('tables.runDuration')}</dt>
            <dd>{run.duration_ms === null ? '—' : t('tables.durationMs', { ms: run.duration_ms })}</dd>
            <dt className="text-muted">{t('tables.runOutcome')}</dt>
            <dd>{t(`tables.outcome.${run.outcome}`)}</dd>
            {run.error_code !== null && (
              <>
                <dt className="text-muted">{t('tables.runError')}</dt>
                <dd>{blockedText(language, run.error_code)}</dd>
              </>
            )}
            {run.batch_id !== null && (
              <dd className="col-span-2">
                <button
                  type="button"
                  className={`${buttonClass.ghost} px-0`}
                  onClick={() => {
                    if (run.batch_id !== null) setUi({ modal: { kind: 'rollbackPreview', batchId: run.batch_id } })
                  }}
                >
                  <RotateCcw size={14} aria-hidden="true" />
                  {t('tables.rollbackPreview')}
                </button>
              </dd>
            )}
          </dl>
        )}
      </section>
    </div>
  )
}

/** "다시 분석": reanalyze with no waiver, then with the conditions the user ticked (06 9.4). */
function ReanalyzeButton({ path, gate }: { path: string; gate: string | null }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const [conditions, setConditions] = useState<string[] | null>(null)
  const [waive, setWaive] = useState<Waiver[]>([])

  const mutation = useMutation({
    mutationFn: (waivers: Waiver[]) => reanalyzeMeasurement(path, waivers),
    onSuccess: ({ job }) => {
      setConditions(null)
      trackJob(client, job, language)
    },
    onError: (error) => {
      if (isApiError(error) && error.code === 'confirmation_required') {
        const raw = error.details?.conditions
        setConditions(Array.isArray(raw) ? raw.filter((item): item is string => typeof item === 'string') : [])
        setWaive([])
        return
      }
      setConditions(null)
      pushNotice('critical', errorMessage(language, error))
    },
  })

  const blocking = (conditions ?? []).filter((code) => !isWaiver(code))
  const waivable = (conditions ?? []).filter(isWaiver)
  const ready = blocking.length === 0 && waivable.every((code) => waive.includes(code))

  return (
    <>
      <button
        type="button"
        className={`${buttonClass.secondary} ml-auto`}
        disabled={gate !== null || mutation.isPending}
        title={gate ?? undefined}
        onClick={() => mutation.mutate([])}
      >
        <RotateCcw size={14} aria-hidden="true" />
        {t('tables.reanalyze')}
      </button>
      <Dialog
        open={conditions !== null}
        onClose={() => setConditions(null)}
        title={t('tables.reanalyzeTitle')}
        description={t('tables.reanalyzeBody')}
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setConditions(null)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className={buttonClass.primary}
              disabled={!ready || mutation.isPending}
              onClick={() => mutation.mutate(waive)}
            >
              {t('tables.reanalyze')}
            </button>
          </>
        }
      >
        <ul className="flex flex-col gap-2 text-sm">
          {waivable.map((code) => (
            <li key={code}>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={waive.includes(code)}
                  onChange={() =>
                    setWaive((current) =>
                      current.includes(code) ? current.filter((item) => item !== code) : [...current, code],
                    )
                  }
                />
                {blockedText(language, code)}
              </label>
            </li>
          ))}
          {blocking.map((code) => (
            <li key={code} className="text-critical">
              {blockedText(language, code)}
            </li>
          ))}
        </ul>
        {blocking.includes('needs_path') && <p className="mt-3 text-sm">{t('tables.needsPathHint')}</p>}
      </Dialog>
    </>
  )
}

function NoteView({ path }: { path: string }) {
  const t = useT()
  const query = useQuery({ queryKey: keys.noteFile(path), queryFn: ({ signal }) => getNote(path, signal) })

  if (query.isPending) return <p className="px-4 py-3 text-sm text-muted">{t('common.loading')}</p>
  if (query.isError) return <ErrorPanel className="m-4" error={query.error} onRetry={() => void query.refetch()} />
  const doc = query.data
  const body = doc.text === null ? '' : doc.text.slice(doc.body_offset ?? 0).trim()

  return (
    <div className="flex flex-col text-sm">
      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.properties')}</h3>
        <table className="w-full text-sm">
          <tbody>
            {doc.properties.map((property) => (
              <tr key={property.key} className="align-top">
                <th scope="row" className="py-0.5 pr-3 text-left font-mono text-xs font-normal text-muted">
                  {property.key}
                </th>
                <td className="py-0.5 break-all">{cellText(property.value, 'text')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className={SECTION}>
        <h3 className={SECTION_TITLE}>{t('tables.body')}</h3>
        {body === '' ? (
          <p className="text-muted">{t('tables.emptyBody')}</p>
        ) : (
          <Suspense fallback={<pre className="font-sans text-sm whitespace-pre-wrap">{body}</pre>}>
            <MarkdownPreview
              source={body}
              variant="note"
              onOpenNote={(target, subpath) => void openNoteByName(target, doc.path, subpath)}
            />
          </Suspense>
        )}
      </section>
    </div>
  )
}
