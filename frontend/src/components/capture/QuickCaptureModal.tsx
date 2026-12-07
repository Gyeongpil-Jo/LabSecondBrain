import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { FilePlus, ListChecks, TriangleExclamationPoint } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getNote } from '@/api/notes'
import { getForm, getLinkOptions, getTemplates, previewRender, renderTemplate } from '@/api/templates'
import type { FormRef, FormSchema, Json, LinkOptionsRequest, RenderPreview, RenderRequest } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteCombobox, suggestionValue } from '@/components/common/NoteCombobox'
import { buttonClass, inputClass, toneClass } from '@/components/common/styles'
import { FormFields, type LinkFieldState } from '@/components/capture/FormFields'
import { templateWarning } from '@/components/capture/messages'
import {
  applyLinkDefault,
  initialValues,
  linkFields,
  nameTokenMissing,
  renderRequest,
  valuesWithout,
  type FormValues,
} from '@/components/capture/formState'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useCapabilities } from '@/components/shell/useShellData'
import { errorMessage, localize, translate, useLanguage, useT, type Language } from '@/i18n'
import { pushNotice } from '@/lib/store'
import { openNote } from '@/nav'

/** 06 7.1: link options are asked again 200 ms after another value changes. */
export const LINK_OPTIONS_DELAY_MS = 200
/** 06 7.1: the preview is asked 400 ms after the last change. */
export const PREVIEW_DELAY_MS = 400

export type QuickCaptureModalProps = {
  /** Open this form directly (palette `capture.entity:<type>` and `action:<id>`); otherwise start with the choice. */
  form?: FormRef
  onClose: () => void
}

/** 06 7.1 and 7.4: choose a form, fill it, see the preview, create (or patch a target note). */
export function QuickCaptureModal({ form, onClose }: QuickCaptureModalProps) {
  const [chosen, setChosen] = useState<FormRef | undefined>(form)
  if (chosen === undefined) return <ChooseStep onChoose={setChosen} onClose={onClose} />
  return (
    <FormStep
      key={`${chosen.kind}:${chosen.id}`}
      form={chosen}
      onBack={form === undefined ? () => setChosen(undefined) : undefined}
      onClose={onClose}
    />
  )
}

function ChooseStep({ onChoose, onClose }: { onChoose: (form: FormRef) => void; onClose: () => void }) {
  const t = useT()
  const language = useLanguage()
  const templates = useQuery({ queryKey: keys.templates(), queryFn: ({ signal }) => getTemplates(signal) })
  const actions = templates.data?.quick_actions ?? []
  const entities = (templates.data?.entities ?? []).filter((entity) => entity.quick_capture)
  const itemClass =
    'flex w-full items-center gap-2 rounded-md border border-border px-3 py-2 text-left text-sm hover:bg-surface-alt'
  return (
    <Dialog open onClose={onClose} title={t('capture.title')} description={t('capture.chooseDescription')} size="md">
      {templates.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {templates.isError && <ErrorPanel error={templates.error} onRetry={() => void templates.refetch()} />}
      {templates.isSuccess && actions.length === 0 && entities.length === 0 && (
        <EmptyState title={t('capture.nothingToCapture')} />
      )}
      {actions.length > 0 && (
        <section aria-labelledby="capture-actions" className="mb-4 flex flex-col gap-2">
          <h3 id="capture-actions" className="text-xs font-semibold tracking-wide text-muted uppercase">
            {t('capture.quickActions')}
          </h3>
          <ul className="flex flex-col gap-1.5">
            {actions.map((action) => (
              <li key={action.id}>
                <button type="button" className={itemClass} onClick={() => onChoose({ kind: 'action', id: action.id })}>
                  <ListChecks size={16} className="shrink-0 text-muted" aria-hidden="true" />
                  <span className="min-w-0 flex-1 truncate">{localize(action.title, language)}</span>
                  <span className="font-mono text-xs text-muted">{action.entity}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {entities.length > 0 && (
        <section aria-labelledby="capture-entities" className="flex flex-col gap-2">
          <h3 id="capture-entities" className="text-xs font-semibold tracking-wide text-muted uppercase">
            {t('capture.entities')}
          </h3>
          <ul className="grid grid-cols-2 gap-1.5">
            {entities.map((entity) => (
              <li key={entity.type}>
                <button
                  type="button"
                  className={itemClass}
                  onClick={() => onChoose({ kind: 'entity', id: entity.type })}
                >
                  <FilePlus size={16} className="shrink-0 text-muted" aria-hidden="true" />
                  <span className="min-w-0 flex-1 truncate">{localize(entity.label, language)}</span>
                  <span className="font-mono text-xs text-muted">{entity.type}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Dialog>
  )
}

function FormStep({ form, onBack, onClose }: { form: FormRef; onBack?: () => void; onClose: () => void }) {
  const t = useT()
  const schema = useQuery({ queryKey: keys.templateForm(form), queryFn: ({ signal }) => getForm(form, signal) })
  if (schema.isSuccess) return <CaptureForm schema={schema.data} onBack={onBack} onClose={onClose} />
  return (
    <Dialog open onClose={onClose} title={t('capture.title')} size="lg">
      {schema.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {schema.isError && <ErrorPanel error={schema.error} onRetry={() => void schema.refetch()} />}
    </Dialog>
  )
}

/** The field an error belongs to: `details.field` of a form code (06 7.1 step 5). */
function errorField(error: unknown): string | null {
  if (!isApiError(error) || error.details === null) return null
  const field = error.details.field
  return typeof field === 'string' ? field : null
}

type FieldErrors = { fields: Record<string, string>; name: string | null; other: unknown }

/** Spreads a preview or render error over the inputs; what fits no input stays `other`. */
function placeError(error: unknown, schema: FormSchema, language: Language): FieldErrors {
  const result: FieldErrors = { fields: {}, name: null, other: null }
  if (error === null || error === undefined) return result
  const field = errorField(error)
  const message = errorMessage(language, error)
  if (field !== null && schema.fields.some((item) => item.key === field)) result.fields[field] = message
  else if (
    schema.name_input !== null &&
    (field === 'name' || (field === null && isApiError(error) && error.code === 'name_conflict'))
  ) {
    result.name = message
  } else result.other = error
  return result
}

/** The workspace note path in the current URL, for prefilling a patch target (06 7.4). */
function useOpenNotePath(): string {
  const location = useLocation()
  if (location.pathname !== '/workspace') return ''
  return new URLSearchParams(location.search).get('path') ?? ''
}

type DebouncedLinkInput = { values: FormValues; queries: Record<string, string> }

function CaptureForm({ schema, onBack, onClose }: { schema: FormSchema; onBack?: () => void; onClose: () => void }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gate = useFeatureGates().quickCapture
  const rawRoot = useCapabilities().data?.roots.raw.host_display ?? null
  const [initial] = useState(() => initialValues(schema))
  const [values, setValues] = useState<FormValues>(initial)
  const [touched, setTouched] = useState<ReadonlySet<string>>(() => new Set())
  const [name, setName] = useState('')
  const [queries, setQueries] = useState<Record<string, string>>({})
  const patch = schema.action === 'patch' && schema.target !== null
  const targetEntity = schema.target?.entity ?? ''

  // Patch target (06 7.4): the person's choice, else the note open in the Workspace when its type fits.
  const openPath = useOpenNotePath()
  const [targetChoice, setTargetChoice] = useState<{ name: string; path: string } | null>(null)
  const prefill = useQuery({
    queryKey: keys.noteFile(openPath),
    queryFn: ({ signal }) => getNote(openPath, signal),
    enabled: patch && openPath !== '' && targetChoice === null,
  })
  const prefillFits = prefill.data !== undefined && prefill.data.type === targetEntity
  const targetPath = targetChoice !== null ? targetChoice.path : prefillFits ? openPath : ''
  const targetName = targetChoice !== null ? targetChoice.name : prefillFits ? (prefill.data?.name ?? '') : ''
  const target = useQuery({
    queryKey: keys.noteFile(targetPath),
    queryFn: ({ signal }) => getNote(targetPath, signal),
    enabled: patch && targetPath !== '',
  })
  const targetSha = target.data?.sha256 ?? ''

  // Link options: dynamic fields follow the other values 200 ms later; the rest use the starting values.
  const links = useMemo(() => linkFields(schema), [schema])
  const [linkInput, setLinkInput] = useState<DebouncedLinkInput>(() => ({ values: initial, queries: {} }))
  const linkRequests: LinkOptionsRequest[] = links.map((field) => {
    const dynamic = field.dynamic_options || field.dynamic_default
    const query = linkInput.queries[field.key]?.trim() ?? ''
    const request: LinkOptionsRequest = {
      form: schema.form,
      field: field.key,
      values: valuesWithout(dynamic ? linkInput.values : initial, field.key),
    }
    if (query !== '') request.q = query
    return request
  })
  const linkResults = useQueries({
    queries: linkRequests.map((request) => ({
      queryKey: keys.linkOptions(request),
      queryFn: ({ signal }: { signal: AbortSignal }) => getLinkOptions(request, signal),
      placeholderData: keepPreviousData,
    })),
  })

  // Values with the server defaults put into untouched link fields (06 7.1 step 3).
  let effective = values
  links.forEach((field, index) => {
    const options = linkResults[index]?.data
    if (options !== undefined) effective = applyLinkDefault(effective, touched, field, options)
  })

  const linkInputJson = JSON.stringify({ values: effective, queries })
  useEffect(() => {
    const timer = setTimeout(() => setLinkInput(JSON.parse(linkInputJson) as DebouncedLinkInput), LINK_OPTIONS_DELAY_MS)
    return () => clearTimeout(timer)
  }, [linkInputJson])

  const linkStates: Record<string, LinkFieldState> = {}
  links.forEach((field, index) => {
    const result = linkResults[index]
    linkStates[field.key] = {
      options: result?.data,
      loading: result?.isFetching ?? false,
      query: queries[field.key] ?? '',
      onQuery: (query) => setQueries((current) => ({ ...current, [field.key]: query })),
    }
  })

  // Preview, 400 ms after the last change (06 7.1 step 4). It never blocks on empty required fields (D-05).
  const request = renderRequest(schema, effective, name, targetPath)
  const requestJson = JSON.stringify(request)
  const [previewJson, setPreviewJson] = useState(requestJson)
  useEffect(() => {
    const timer = setTimeout(() => setPreviewJson(requestJson), PREVIEW_DELAY_MS)
    return () => clearTimeout(timer)
  }, [requestJson])
  const previewRequest = useMemo(() => JSON.parse(previewJson) as RenderRequest, [previewJson])
  // Judged on the delayed request itself: the server answers it with name_token_missing or invalid_name.
  const previewNameMissing = nameTokenMissing(schema, previewRequest.values, previewRequest.name ?? '')
  const previewEnabled = gate === null && !previewNameMissing && (!patch || previewRequest.target !== undefined)
  const preview = useQuery({
    queryKey: keys.renderPreview(previewRequest),
    queryFn: ({ signal }) => previewRender(previewRequest, signal),
    enabled: previewEnabled,
    placeholderData: keepPreviousData,
    staleTime: 0,
  })

  const render = useMutation({
    mutationFn: (body: RenderRequest) => renderTemplate(body, patch ? targetSha : undefined),
    onSuccess: (result) => {
      if (result.filled_keys.length > 0) {
        pushNotice(
          'warning',
          translate(language, 'capture.savedFilled', {
            count: result.filled_keys.length,
            keys: result.filled_keys.join(', '),
          }),
        )
      }
      if (result.op === 'patch') {
        void client.invalidateQueries({ queryKey: keys.noteFile(result.path) })
        void client.invalidateQueries({ queryKey: keys.links(result.path) })
        pushNotice('success', translate(language, 'capture.patched', { name: result.name }))
        onClose()
        return
      }
      onClose()
      openNote(result.path)
    },
  })

  const change = (key: string, value: Json): void => {
    setValues({ ...effective, [key]: value })
    setTouched((current) => (current.has(key) ? current : new Set([...current, key])))
    render.reset()
  }

  const previewErrors = placeError(preview.isError ? preview.error : null, schema, language)
  const renderErrors = placeError(render.isError ? render.error : null, schema, language)
  const fieldErrors = { ...previewErrors.fields, ...renderErrors.fields }
  const nameError = renderErrors.name ?? previewErrors.name
  const missingToken = nameTokenMissing(schema, effective, name)
  const blocked =
    gate !== null ||
    missingToken ||
    preview.isError ||
    render.isPending ||
    (patch && (targetPath === '' || targetSha === ''))

  return (
    <Dialog
      open
      onClose={onClose}
      title={localize(schema.title, language)}
      description={<span className="font-mono text-xs">{schema.entity}</span>}
      size="xl"
      closeOnBackdrop={false}
      footer={
        <>
          {onBack !== undefined && (
            <button type="button" className={`${buttonClass.ghost} mr-auto`} onClick={onBack}>
              {t('capture.back')}
            </button>
          )}
          <button type="button" className={buttonClass.secondary} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={blocked}
            title={gate ?? (missingToken ? t('capture.nameTokenMissing') : undefined)}
            onClick={() => render.mutate(request)}
          >
            {render.isPending ? t('capture.creating') : patch ? t('capture.apply') : t('capture.create')}
          </button>
        </>
      }
    >
      <div className="capture-layout">
        <div className="flex min-w-0 flex-col gap-3">
          {gate !== null && (
            <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="status">
              {gate}
            </p>
          )}
          {patch && (
            <div className="flex flex-col gap-1">
              <label className="text-sm font-medium" htmlFor="capture-target">
                {t('capture.targetLabel', { entity: targetEntity })}
              </label>
              <NoteCombobox
                id="capture-target"
                label={t('capture.targetLabel', { entity: targetEntity })}
                value={targetName}
                types={[targetEntity]}
                placeholder={t('capture.targetHint')}
                onChange={(text) => setTargetChoice({ name: text, path: '' })}
                onSelect={(hit) => setTargetChoice({ name: suggestionValue(hit), path: hit.path })}
              />
              {targetChoice === null && prefill.data !== undefined && !prefillFits && (
                <p className="text-xs text-muted">{t('capture.targetWrongType', { entity: targetEntity })}</p>
              )}
              {target.isError && <ErrorPanel error={target.error} />}
            </div>
          )}
          {schema.action === 'create' && schema.name_input !== null && (
            <div className="flex flex-col gap-1">
              <label className="text-sm font-medium" htmlFor="capture-name">
                {t('capture.nameLabel')}
                <span className="ml-0.5 text-critical" aria-hidden="true">
                  *
                </span>
              </label>
              <input
                id="capture-name"
                className={inputClass}
                value={name}
                placeholder={
                  schema.name_input.example === null
                    ? undefined
                    : t('capture.namePlaceholder', { example: schema.name_input.example })
                }
                aria-describedby={nameError === null ? undefined : 'capture-name-error'}
                onChange={(event) => {
                  setName(event.target.value)
                  render.reset()
                }}
              />
              {nameError !== null && (
                <p id="capture-name-error" className="text-xs text-critical" role="alert">
                  {nameError}
                </p>
              )}
            </div>
          )}
          <FormFields
            fields={schema.fields}
            values={effective}
            onChange={change}
            links={linkStates}
            errors={fieldErrors}
            rawRoot={rawRoot}
          />
          {renderErrors.other !== null && <ErrorPanel error={renderErrors.other} />}
        </div>
        <PreviewPanel
          preview={previewNameMissing ? undefined : preview.data}
          pending={preview.isFetching || previewJson !== requestJson}
          error={previewErrors.other}
          needsTarget={patch && targetPath === ''}
          missingToken={missingToken}
        />
      </div>
    </Dialog>
  )
}

function PreviewPanel({
  preview,
  pending,
  error,
  needsTarget,
  missingToken,
}: {
  preview: RenderPreview | undefined
  pending: boolean
  error: unknown
  needsTarget: boolean
  missingToken: boolean
}) {
  const t = useT()
  const language = useLanguage()
  return (
    <section aria-labelledby="capture-preview" className="capture-preview flex min-w-0 flex-col gap-2">
      <h3 id="capture-preview" className="text-sm font-semibold">
        {t('capture.preview')}
        {pending && <span className="ml-2 text-xs font-normal text-muted">{t('capture.previewPending')}</span>}
      </h3>
      {needsTarget && <p className="text-sm text-muted">{t('capture.previewNeedsTarget')}</p>}
      {missingToken && <p className="text-xs text-muted">{t('capture.nameTokenMissing')}</p>}
      {error !== null && <ErrorPanel error={error} />}
      {preview !== undefined && error === null && !needsTarget && (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
            <dt className="text-muted">{t('capture.previewName')}</dt>
            <dd className="min-w-0 truncate font-medium">{preview.name}</dd>
            <dt className="text-muted">{t('capture.previewPath')}</dt>
            <dd className="min-w-0 truncate font-mono text-xs">{preview.path}</dd>
          </dl>
          {preview.filled_keys.length > 0 && (
            <p
              className={`flex items-start gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
              role="status"
            >
              <TriangleExclamationPoint size={14} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
              {t('capture.previewFilled', {
                count: preview.filled_keys.length,
                keys: preview.filled_keys.join(', '),
              })}
            </p>
          )}
          {preview.auto_filled.length > 0 && (
            <p className="text-xs text-muted">
              {t('capture.previewAutoFilled', { keys: preview.auto_filled.join(', ') })}
            </p>
          )}
          {preview.warnings.length > 0 && (
            <div className="text-sm">
              <p className="font-medium">{t('capture.previewWarnings')}</p>
              <ul className="list-disc pl-5 text-muted">
                {preview.warnings.map((warning, index) => {
                  const { text, raw } = templateWarning(language, warning)
                  return (
                    <li key={`${index}:${warning}`} title={raw}>
                      {text}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          <details className="text-sm">
            <summary className="cursor-pointer text-muted">{t('capture.previewText')}</summary>
            <pre className="capture-preview-text">{preview.text}</pre>
          </details>
        </>
      )}
    </section>
  )
}
