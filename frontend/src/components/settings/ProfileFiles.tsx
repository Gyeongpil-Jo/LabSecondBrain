import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FilePlus, FileText, Puzzle } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getPluginTrust, getProfileFile, listProfileFiles, saveProfileFile, validateProfile } from '@/api/profiles'
import type { ProfileFileInfo, ProfileInfo, ProfileLoadReport } from '@/api/types'
import { DiffView } from '@/components/common/DiffView'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass, toneClass } from '@/components/common/styles'
import type { EditorLanguage } from '@/components/editor/CodeEditor'
import { useKnapDiagnostics } from '@/components/editor/knapValidation'
import { ProfileErrors } from '@/components/settings/ProfileErrors'
import { PluginFileTable } from '@/components/settings/PluginTrustDialog'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { translate, useLanguage, useT, type Language } from '@/i18n'
import { pushNotice, resolveTheme, useUi } from '@/lib/store'

const CodeEditor = lazy(() =>
  import('@/components/editor/CodeEditor').then((module) => ({ default: module.CodeEditor })),
)

/** 01 11: template names are `^[a-z][a-z0-9_]*\.knap\.md$`; the person types the part before `.knap.md`. */
export const TEMPLATE_NAME = /^[a-z][a-z0-9_]*$/
/** The text a new template starts with; the profile check (01 3.1) still decides whether it can be saved. */
export const NEW_TEMPLATE_TEXT = '---\ntype: \n---\n'

export function templatePath(name: string): string {
  return `templates/${name}.knap.md`
}

/** `plugins/*.py` are only listed (01 11). */
export function isPluginFile(path: string): boolean {
  return path.endsWith('.py')
}

/** profile.yaml is YAML; templates are knap (06 6.8). */
export function editorLanguageFor(path: string): EditorLanguage {
  return path.endsWith('.knap.md') ? 'knap' : 'yaml'
}

function formatTime(language: Language, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(language, { dateStyle: 'short', timeStyle: 'short' }).format(date)
}

type Selection = { path: string; isNew: boolean }

/** 06 6.8 profiles › files: list, CodeEditor (yaml / knap), validate, save with If-Match. */
export function ProfileFiles({ profile }: { profile: ProfileInfo }) {
  const t = useT()
  const files = useQuery({
    queryKey: keys.profileFiles(profile.id),
    queryFn: ({ signal }) => listProfileFiles(profile.id, signal),
  })
  const [selection, setSelection] = useState<Selection | null>(null)
  const [newName, setNewName] = useState<string | null>(null)
  const writable = profile.source === 'user' && profile.editable
  const items = files.data?.items ?? []
  const selectedInfo = items.find((item) => item.path === selection?.path)
  const nameValid = newName !== null && TEMPLATE_NAME.test(newName.trim())

  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
      <div className="flex flex-col gap-2">
        {files.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
        {files.isError && <ErrorPanel error={files.error} onRetry={() => void files.refetch()} />}
        <ul aria-label={t('settings.fileListLabel')} className="flex flex-col gap-0.5">
          {items.map((file) => {
            const Icon = isPluginFile(file.path) ? Puzzle : FileText
            return (
              <li key={file.path}>
                <button
                  type="button"
                  aria-current={selection?.path === file.path ? 'true' : undefined}
                  className={`flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-surface-alt ${
                    selection?.path === file.path ? 'bg-surface-alt' : ''
                  }`}
                  onClick={() => setSelection({ path: file.path, isNew: false })}
                >
                  <Icon size={14} className="shrink-0 text-muted" aria-hidden="true" />
                  <span className="min-w-0 truncate font-mono text-xs">{file.path}</span>
                </button>
              </li>
            )
          })}
        </ul>
        {writable &&
          (newName === null ? (
            <button type="button" className={`${buttonClass.ghost} self-start`} onClick={() => setNewName('')}>
              <FilePlus size={14} aria-hidden="true" />
              {t('settings.newTemplate')}
            </button>
          ) : (
            <form
              className="flex flex-col gap-1 text-sm"
              onSubmit={(event) => {
                event.preventDefault()
                if (!nameValid) return
                setSelection({ path: templatePath(newName.trim()), isNew: true })
                setNewName(null)
              }}
            >
              <label className="flex flex-col gap-1">
                {t('settings.newTemplateName')}
                <input className={inputClass} value={newName} onChange={(event) => setNewName(event.target.value)} />
              </label>
              <span className={`text-xs ${newName !== '' && !nameValid ? 'text-critical' : 'text-muted'}`}>
                {newName !== '' && !nameValid ? t('settings.newTemplateInvalid') : t('settings.newTemplateHint')}
              </span>
              <div className="flex gap-2">
                <button type="submit" className={buttonClass.secondary} disabled={!nameValid}>
                  {t('settings.newTemplateCreate')}
                </button>
                <button type="button" className={buttonClass.ghost} onClick={() => setNewName(null)}>
                  {t('common.cancel')}
                </button>
              </div>
            </form>
          ))}
      </div>
      <div className="min-w-0">
        {profile.source === 'builtin' && (
          <p className={`mb-3 rounded-md border px-3 py-2 text-sm ${toneClass.info}`}>
            {t('settings.builtinReadOnly')}
          </p>
        )}
        {selection === null && <p className="text-sm text-muted">{t('settings.chooseFile')}</p>}
        {selection !== null && isPluginFile(selection.path) && selectedInfo !== undefined && (
          <PluginInfo profileId={profile.id} file={selectedInfo} />
        )}
        {selection !== null && !isPluginFile(selection.path) && (
          <FileEditor
            key={`${selection.path}:${String(selection.isNew)}`}
            profile={profile}
            path={selection.path}
            isNew={selection.isNew}
            editable={writable && (selection.isNew || selectedInfo?.editable !== false)}
          />
        )}
      </div>
    </div>
  )
}

function PluginInfo({ profileId, file }: { profileId: string; file: ProfileFileInfo }) {
  const t = useT()
  const language = useLanguage()
  const trust = useQuery({
    queryKey: keys.pluginTrust(profileId),
    queryFn: ({ signal }) => getPluginTrust(profileId, signal),
  })
  const confirmedAt = trust.data?.confirmed_at ?? null
  return (
    <div className="flex flex-col gap-3 text-sm">
      <p className="text-muted">{t('settings.pluginFile')}</p>
      <PluginFileTable files={[file]} />
      <p>
        <span className="text-muted">{t('settings.pluginConfirmedAt')}: </span>
        {trust.isSuccess &&
          (confirmedAt === null ? t('settings.pluginNotConfirmed') : formatTime(language, confirmedAt))}
      </p>
    </div>
  )
}

function FileEditor({
  profile,
  path,
  isNew,
  editable,
}: {
  profile: ProfileInfo
  path: string
  isNew: boolean
  editable: boolean
}) {
  const t = useT()
  const file = useQuery({
    queryKey: keys.profileFile(profile.id, path),
    queryFn: ({ signal }) => getProfileFile(profile.id, path, signal),
    enabled: !isNew,
    staleTime: 0,
  })
  if (isNew) return <Editor profile={profile} path={path} initialText={NEW_TEMPLATE_TEXT} initialSha={null} editable />
  if (file.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (file.isError) return <ErrorPanel error={file.error} onRetry={() => void file.refetch()} />
  return (
    <Editor
      profile={profile}
      path={path}
      initialText={file.data.text}
      initialSha={file.data.sha256}
      editable={editable && file.data.editable}
    />
  )
}

type DiskVersion = { sha256: string; text: string }

/** `details.current` of 409 write_conflict; null when the file is gone (05 1.3). */
function diskVersionOf(error: unknown): DiskVersion | null {
  if (!isApiError(error) || error.details === null) return null
  const current = error.details.current
  if (typeof current !== 'object' || current === null) return null
  const { sha256, text } = current as Record<string, unknown>
  return typeof sha256 === 'string' && typeof text === 'string' ? { sha256, text } : null
}

function reportOf(error: unknown): ProfileLoadReport | null {
  if (!isApiError(error) || error.code !== 'profile_invalid' || error.details === null) return null
  const report = error.details.report
  return typeof report === 'object' && report !== null ? (report as ProfileLoadReport) : null
}

function Editor({
  profile,
  path,
  initialText,
  initialSha,
  editable,
}: {
  profile: ProfileInfo
  path: string
  initialText: string
  initialSha: string | null
  editable: boolean
}) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const dark = resolveTheme(useUi((state) => state.theme)) === 'dark'
  const editorLanguage = editorLanguageFor(path)
  const [text, setText] = useState(initialText)
  const [base, setBase] = useState<{ text: string; sha: string | null }>({ text: initialText, sha: initialSha })
  const [report, setReport] = useState<ProfileLoadReport | null>(null)
  const [conflict, setConflict] = useState<DiskVersion | 'gone' | null>(null)
  const [askOverwrite, setAskOverwrite] = useState(false)
  const diagnostics = useKnapDiagnostics(text, editorLanguage === 'knap' && gates.templateValidate === null)
  const dirty = text !== base.text

  const validate = useMutation({
    mutationFn: (source: string) => validateProfile(profile.id, { [path]: source }),
    onSuccess: setReport,
  })

  const save = useMutation({
    mutationFn: ({ source, sha }: { source: string; sha: string | null }) =>
      saveProfileFile(profile.id, path, source, sha ?? undefined),
    onSuccess: (result, { source }) => {
      setBase({ text: source, sha: result.sha256 })
      setReport(result.report)
      setConflict(null)
      setAskOverwrite(false)
      client.setQueryData(keys.profileFile(profile.id, path), {
        path,
        text: source,
        sha256: result.sha256,
        editable: true,
      })
      void client.invalidateQueries({ queryKey: keys.profileFiles(profile.id) })
      void client.invalidateQueries({ queryKey: keys.profiles() })
      pushNotice('success', translate(language, 'settings.saved', { path }))
    },
    onError: (error) => {
      const invalid = reportOf(error)
      if (invalid !== null) setReport(invalid)
      if (isApiError(error) && error.code === 'write_conflict') setConflict(diskVersionOf(error) ?? 'gone')
    },
  })

  const saveError =
    save.isError && reportOf(save.error) === null && !(isApiError(save.error) && save.error.code === 'write_conflict')

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <code className="mr-auto font-mono text-sm">{path}</code>
        {dirty && <span className="text-xs text-warning">{t('settings.unsaved')}</span>}
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={validate.isPending}
          onClick={() => validate.mutate(text)}
        >
          {validate.isPending ? t('settings.validating') : t('settings.validate')}
        </button>
        {editable && (
          <button
            type="button"
            className={buttonClass.primary}
            disabled={save.isPending || (!dirty && base.sha !== null)}
            onClick={() => save.mutate({ source: text, sha: base.sha })}
          >
            {save.isPending ? t('settings.saving') : t('settings.save')}
          </button>
        )}
      </div>
      {!editable && <p className="text-xs text-muted">{t('settings.readOnlyFile')}</p>}
      <div className="max-h-[60vh] min-h-48 overflow-auto rounded-md border border-border">
        <Suspense fallback={<p className="p-3 text-sm text-muted">{t('settings.editorLoading')}</p>}>
          <CodeEditor
            value={text}
            onChange={setText}
            language={editorLanguage}
            dark={dark}
            readOnly={!editable}
            diagnostics={diagnostics}
            onSave={editable ? (source) => save.mutate({ source, sha: base.sha }) : undefined}
          />
        </Suspense>
      </div>
      {validate.isError && <ErrorPanel error={validate.error} />}
      {saveError && <ErrorPanel error={save.error} />}
      {report !== null && <ReportView report={report} />}
      {conflict !== null && (
        <section
          aria-label={t('settings.conflictTitle')}
          className={`flex flex-col gap-2 rounded-md border px-3 py-2 text-sm ${toneClass.warning}`}
        >
          <p className="font-medium">{t('settings.conflictTitle')}</p>
          {conflict === 'gone' ? (
            <p>{t('settings.conflictGone')}</p>
          ) : (
            <>
              <p>{t('settings.conflictBody')}</p>
              <DiffView
                before={conflict.text}
                after={text}
                beforeLabel={t('settings.conflictDisk')}
                afterLabel={t('settings.conflictMine')}
              />
            </>
          )}
          <div className="flex flex-wrap gap-2">
            {conflict !== 'gone' && (
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => {
                  setText(conflict.text)
                  setBase({ text: conflict.text, sha: conflict.sha256 })
                  setConflict(null)
                  save.reset()
                }}
              >
                {t('settings.conflictLoadDisk')}
              </button>
            )}
            {conflict !== 'gone' &&
              (askOverwrite ? (
                <>
                  <span className="self-center">{t('settings.conflictOverwriteConfirm')}</span>
                  <button
                    type="button"
                    className={buttonClass.danger}
                    onClick={() => save.mutate({ source: text, sha: conflict.sha256 })}
                  >
                    {t('settings.conflictOverwrite')}
                  </button>
                </>
              ) : (
                <button type="button" className={buttonClass.danger} onClick={() => setAskOverwrite(true)}>
                  {t('settings.conflictOverwrite')}
                </button>
              ))}
            <button
              type="button"
              className={buttonClass.ghost}
              onClick={() => {
                setConflict(null)
                setAskOverwrite(false)
                save.reset()
              }}
            >
              {t('common.close')}
            </button>
          </div>
        </section>
      )}
    </div>
  )
}

function ReportView({ report }: { report: ProfileLoadReport }) {
  const t = useT()
  if (report.valid) {
    return (
      <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.success}`} role="status">
        {t('settings.reportValid')}
      </p>
    )
  }
  return (
    <div className="flex flex-col gap-1" role="status">
      <p className="text-sm font-medium text-critical">
        {t('settings.reportInvalid', { count: report.errors.length })}
      </p>
      <ProfileErrors errors={report.errors} />
    </div>
  )
}
