import { useMutation, useQuery } from '@tanstack/react-query'
import { Undo2 } from 'lucide-react'
import { useId, useState } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getProfile } from '@/api/profiles'
import { commitBatch, getTemplates, previewBatch, type BatchPreviewRequest } from '@/api/templates'
import type { BatchFormat, BatchPreview, BatchRow, JsonObject } from '@/api/types'
import { partialCommitOf, rowCodeText, sizeLimitText, templateWarning } from '@/components/capture/messages'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass, toneClass } from '@/components/common/styles'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useCapabilities } from '@/components/shell/useShellData'
import { codeMessage, errorMessage, localize, useLanguage, useT, type Language } from '@/i18n'
import { setUi } from '@/lib/store'

/** 06 7.3: at most this many preview rows are drawn. */
export const BATCH_ROWS_SHOWN = 200
const FORMATS: readonly BatchFormat[] = ['csv', 'json', 'bibtex', 'csl_json']
const ACCEPT = '.csv,.json,.bib'
/** Commit answers after which the preview is gone (404 import_expired, 409 batch_partially_committed). */
const USED_UP_CODES: ReadonlySet<string> = new Set(['import_expired', 'batch_partially_committed'])

type RowFilter = 'all' | BatchRow['status']

/** The format a file name implies (05 3.4: the default is the extension). */
export function formatForFile(name: string): BatchFormat {
  const lower = name.toLowerCase()
  if (lower.endsWith('.bib')) return 'bibtex'
  if (lower.endsWith('.json')) return 'json'
  return 'csv'
}

/** BibTeX and CSL-JSON make literature notes and take no entity (03 2.3). */
export function formatTakesEntity(format: BatchFormat): boolean {
  return format === 'csv' || format === 'json'
}

/** Field keys an entity declares, read from the ProfileSnapshot JSON (`profile.entities[type].fields[].key`). */
export function entityFieldKeys(profile: JsonObject | null | undefined, entity: string): string[] {
  const entities = profile?.entities
  if (typeof entities !== 'object' || entities === null || Array.isArray(entities)) return []
  const declaration = entities[entity]
  if (typeof declaration !== 'object' || declaration === null || Array.isArray(declaration)) return []
  const fields = declaration.fields
  if (!Array.isArray(fields)) return []
  return fields.flatMap((field) =>
    typeof field === 'object' && field !== null && !Array.isArray(field) && typeof field.key === 'string'
      ? [field.key]
      : [],
  )
}

function formatTime(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'short' }).format(date)
}

/** 06 7.3: upload, preview with row checks and column mapping, then import as one batch. */
export function BatchImportModal({ onClose }: { onClose: () => void }) {
  const t = useT()
  const language = useLanguage()
  const ids = useId()
  const gate = useFeatureGates().batchImport
  const limit = useCapabilities().data?.limits.batch_max_bytes ?? null
  const templates = useQuery({ queryKey: keys.templates(), queryFn: ({ signal }) => getTemplates(signal) })
  const profileId = templates.data?.profile_id ?? ''
  const profile = useQuery({
    queryKey: keys.profile(profileId),
    queryFn: ({ signal }) => getProfile(profileId, signal),
    enabled: profileId !== '',
  })

  const [file, setFile] = useState<File | null>(null)
  const [entity, setEntity] = useState('')
  const [format, setFormat] = useState<BatchFormat>('csv')
  const [columnMap, setColumnMap] = useState<Record<string, string | null>>({})
  const [filter, setFilter] = useState<RowFilter>('all')
  const [skipInvalid, setSkipInvalid] = useState(false)

  const preview = useMutation({ mutationFn: (request: BatchPreviewRequest) => previewBatch(request) })
  const commit = useMutation({
    mutationFn: (jobId: string) => commitBatch(jobId, skipInvalid),
    onError: (error) => {
      // Both answers mean the preview is used up (03 2.3: a commit takes it once).
      if (isApiError(error) && USED_UP_CODES.has(error.code)) preview.reset()
    },
  })

  const tooLarge = file !== null && limit !== null && file.size > limit
  const takesEntity = formatTakesEntity(format)
  const canPreview = file !== null && !tooLarge && (!takesEntity || entity !== '') && gate === null
  const entityError =
    isApiError(preview.error) && preview.error.code === 'entity_not_importable'
      ? errorMessage(language, preview.error)
      : null

  const runPreview = (map: Record<string, string | null> | undefined): void => {
    if (file === null || !canPreview) return
    const request: BatchPreviewRequest = { file, fileName: file.name, format }
    if (takesEntity) request.entity = entity
    if (map !== undefined && Object.keys(map).length > 0) request.columnMap = map
    commit.reset()
    preview.mutate(request)
  }

  const resetPreview = (): void => {
    preview.reset()
    commit.reset()
    setColumnMap({})
  }

  const chooseFile = (next: File | null): void => {
    setFile(next)
    if (next !== null) setFormat(formatForFile(next.name))
    resetPreview()
  }

  const data = preview.data
  const result = commit.data
  const expired = isApiError(commit.error) && commit.error.code === 'import_expired'
  const partial = partialCommitOf(commit.error)
  const sizeLimit =
    isApiError(preview.error) && preview.error.code === 'size_limit'
      ? sizeLimitText(language, preview.error.details)
      : null
  const startAgain = (
    <button
      type="button"
      className={`${buttonClass.secondary} self-start`}
      disabled={!canPreview || preview.isPending}
      onClick={() => runPreview(columnMap)}
    >
      {t('capture.batchStartAgain')}
    </button>
  )

  return (
    <Dialog open onClose={onClose} title={t('capture.batchTitle')} size="xl" closeOnBackdrop={false}>
      <div className="flex flex-col gap-4">
        {gate !== null && (
          <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="status">
            {gate}
          </p>
        )}
        <div className="grid grid-cols-3 gap-3">
          <label className="flex flex-col gap-1 text-sm font-medium" htmlFor={`${ids}-file`}>
            {t('capture.batchFile')}
            <input
              id={`${ids}-file`}
              type="file"
              accept={ACCEPT}
              className="text-sm"
              onChange={(event) => chooseFile(event.target.files?.[0] ?? null)}
            />
          </label>
          <div className="flex flex-col gap-1 text-sm font-medium">
            <label htmlFor={`${ids}-entity`}>{t('capture.batchEntity')}</label>
            <select
              id={`${ids}-entity`}
              className={inputClass}
              value={takesEntity ? entity : ''}
              disabled={!takesEntity}
              aria-describedby={entityError === null ? undefined : `${ids}-entity-error`}
              onChange={(event) => {
                setEntity(event.target.value)
                resetPreview()
              }}
            >
              <option value="">{t('capture.batchEntityNone')}</option>
              {(templates.data?.entities ?? []).map((item) => (
                <option key={item.type} value={item.type}>
                  {localize(item.label, language)} ({item.type})
                </option>
              ))}
            </select>
            {!takesEntity && (
              <span className="text-xs font-normal text-muted">{t('capture.batchEntityLiterature')}</span>
            )}
            {entityError !== null && (
              <span id={`${ids}-entity-error`} className="text-xs font-normal text-critical" role="alert">
                {entityError}
              </span>
            )}
          </div>
          <label className="flex flex-col gap-1 text-sm font-medium">
            {t('capture.batchFormat')}
            <select
              className={inputClass}
              value={format}
              onChange={(event) => {
                setFormat(event.target.value as BatchFormat)
                resetPreview()
              }}
            >
              {FORMATS.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
        </div>
        {tooLarge && file !== null && limit !== null && (
          <p className="text-sm text-critical" role="alert">
            {t('capture.batchTooLarge', { size: file.size, limit })}
          </p>
        )}
        <div>
          <button
            type="button"
            className={buttonClass.secondary}
            disabled={!canPreview || preview.isPending}
            title={gate ?? undefined}
            onClick={() => runPreview(undefined)}
          >
            {preview.isPending ? t('capture.batchPreviewing') : t('capture.batchPreview')}
          </button>
        </div>
        {sizeLimit !== null && (
          <p className="text-sm text-critical" role="alert">
            {sizeLimit}
          </p>
        )}
        {preview.isError && entityError === null && sizeLimit === null && <ErrorPanel error={preview.error} />}
        {expired && (
          <div className={`flex flex-col gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="alert">
            <p>{t('capture.batchExpired')}</p>
            {startAgain}
          </div>
        )}
        {partial !== null && (
          <section
            className={`flex flex-col gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
            role="alert"
          >
            <p className="font-medium">{t('capture.batchPartialTitle', { count: partial.created.length })}</p>
            <p>{t('capture.batchPartialCause', { reason: codeMessage(language, 'error', partial.cause) })}</p>
            <p>{t('capture.batchPartialHelp')}</p>
            <p className="text-muted">{t('capture.batchPartialCreated')}</p>
            <ul className="max-h-40 list-disc overflow-auto pl-5 font-mono text-xs">
              {partial.created.map((path) => (
                <li key={path}>{path}</li>
              ))}
            </ul>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => setUi({ modal: { kind: 'rollbackPreview', batchId: partial.batch_id } })}
              >
                <Undo2 size={14} aria-hidden="true" />
                {t('capture.batchRollback')}
              </button>
              {startAgain}
            </div>
          </section>
        )}

        {data !== undefined && result === undefined && (
          <PreviewView
            data={data}
            filter={filter}
            onFilter={setFilter}
            fieldKeys={entityFieldKeys(profile.data?.profile, data.entity ?? entity)}
            columnMap={columnMap}
            onColumnMap={setColumnMap}
            onRemap={() => runPreview(columnMap)}
            remapping={preview.isPending}
          />
        )}
        {data !== undefined && result === undefined && (
          <div className="flex items-center justify-end gap-3">
            {data.errors + data.conflicts > 0 && (
              <label className="mr-auto flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={skipInvalid}
                  onChange={(event) => setSkipInvalid(event.target.checked)}
                />
                {t('capture.batchSkip')}
              </label>
            )}
            <button
              type="button"
              className={buttonClass.primary}
              disabled={
                gate !== null || commit.isPending || data.ok === 0 || (data.errors + data.conflicts > 0 && !skipInvalid)
              }
              onClick={() => commit.mutate(data.job_id)}
            >
              {commit.isPending ? t('capture.batchRunning') : t('capture.batchRun', { count: data.ok })}
            </button>
          </div>
        )}
        {commit.isError && !expired && partial === null && <ErrorPanel error={commit.error} />}
        {result !== undefined && (
          <section className="flex flex-col gap-2 text-sm" role="status">
            <p className="font-medium">{t('capture.batchCreated', { count: result.created.length })}</p>
            {result.skipped.length > 0 && (
              <div>
                <p className="text-muted">{t('capture.batchSkipped')}</p>
                <ul className="list-disc pl-5">
                  {result.skipped.map((item) => (
                    <li key={item.row}>
                      {t('capture.batchRow')} {item.row}: {rowCodeText(language, item.code)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <button
              type="button"
              className={`${buttonClass.secondary} self-start`}
              onClick={() => setUi({ modal: { kind: 'rollbackPreview', batchId: result.batch_id } })}
            >
              <Undo2 size={14} aria-hidden="true" />
              {t('capture.batchRollback')}
            </button>
          </section>
        )}
      </div>
    </Dialog>
  )
}

function PreviewView({
  data,
  filter,
  onFilter,
  fieldKeys,
  columnMap,
  onColumnMap,
  onRemap,
  remapping,
}: {
  data: BatchPreview
  filter: RowFilter
  onFilter: (filter: RowFilter) => void
  fieldKeys: string[]
  columnMap: Record<string, string | null>
  onColumnMap: (map: Record<string, string | null>) => void
  onRemap: () => void
  remapping: boolean
}) {
  const t = useT()
  const language = useLanguage()
  const rows = filter === 'all' ? data.rows : data.rows.filter((row) => row.status === filter)
  const shown = rows.slice(0, BATCH_ROWS_SHOWN)
  const statusLabel = (status: BatchRow['status']): string =>
    status === 'ok'
      ? t('capture.batchStatusOk')
      : status === 'error'
        ? t('capture.batchStatusError')
        : t('capture.batchStatusConflict')
  return (
    <section className="flex flex-col gap-3" aria-label={t('capture.batchPreview')}>
      <p className="text-sm font-medium">
        {t('capture.batchSummary', { total: data.total, ok: data.ok, errors: data.errors, conflicts: data.conflicts })}
      </p>
      <p className="text-xs text-muted">{t('capture.batchExpires', { time: formatTime(language, data.expires_at) })}</p>

      {data.ignored_columns.length > 0 && (
        <div className="flex flex-col gap-2 rounded-md border border-border p-3">
          <p className="text-sm font-medium">{t('capture.batchIgnored')}</p>
          <ul className="grid grid-cols-2 gap-2">
            {data.ignored_columns.map((column) => (
              <li key={column}>
                <label className="flex items-center gap-2 text-sm">
                  <span className="min-w-0 flex-1 truncate font-mono text-xs">{column}</span>
                  <select
                    className={`${inputClass} w-40`}
                    value={columnMap[column] ?? ''}
                    onChange={(event) =>
                      onColumnMap({ ...columnMap, [column]: event.target.value === '' ? null : event.target.value })
                    }
                  >
                    <option value="">{t('capture.batchIgnore')}</option>
                    {fieldKeys.map((key) => (
                      <option key={key} value={key}>
                        {key}
                      </option>
                    ))}
                  </select>
                </label>
              </li>
            ))}
          </ul>
          <button
            type="button"
            className={`${buttonClass.secondary} self-start`}
            disabled={remapping}
            onClick={onRemap}
          >
            {t('capture.batchRemap')}
          </button>
        </div>
      )}

      <label className="flex items-center gap-2 text-sm">
        {t('capture.batchFilter')}
        <select
          className={`${inputClass} w-40`}
          value={filter}
          onChange={(event) => onFilter(event.target.value as RowFilter)}
        >
          <option value="all">{t('capture.batchFilterAll')}</option>
          <option value="ok">{t('capture.batchStatusOk')}</option>
          <option value="error">{t('capture.batchStatusError')}</option>
          <option value="conflict">{t('capture.batchStatusConflict')}</option>
        </select>
      </label>
      <div className="max-h-80 overflow-auto rounded-md border border-border">
        <table className="capture-table w-full text-sm">
          <thead>
            <tr>
              <th scope="col">{t('capture.batchRow')}</th>
              <th scope="col">{t('capture.batchStatus')}</th>
              <th scope="col">{t('capture.batchName')}</th>
              <th scope="col">{t('capture.batchFilled')}</th>
              <th scope="col">{t('capture.batchWarnings')}</th>
              <th scope="col">{t('capture.batchErrors')}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr key={row.row} data-status={row.status}>
                <td className="font-mono text-xs">{row.row}</td>
                <td className={row.status === 'ok' ? 'text-success' : 'text-critical'}>{statusLabel(row.status)}</td>
                <td className="min-w-0">{row.name ?? ''}</td>
                <td className="font-mono text-xs">{row.filled_keys.join(', ')}</td>
                <td className="text-xs">
                  {row.warnings.map((warning, index) => {
                    const { text, raw } = templateWarning(language, warning)
                    return (
                      <span key={`${index}:${warning}`} className="block" title={raw}>
                        {text}
                      </span>
                    )
                  })}
                </td>
                <td className="text-xs">
                  {row.errors.map((error) => (
                    <span key={`${error.code}:${error.field ?? ''}`} className="block">
                      {error.field !== null && <span className="font-mono">{error.field}: </span>}
                      {rowCodeText(language, error.code)}
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > BATCH_ROWS_SHOWN && (
        <p className="text-xs text-muted">{t('capture.batchShown', { shown: BATCH_ROWS_SHOWN, count: rows.length })}</p>
      )}
    </section>
  )
}
