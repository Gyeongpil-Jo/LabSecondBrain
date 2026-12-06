// The note editor of the Workspace (06 5.2): status banners, Properties and
// an edit / split / preview area. Saving is explicit (Mod-s or the button).

import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Columns2, Eye, PencilLine, Save, Trash2, TriangleAlert, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useBlocker } from 'react-router'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getNoteLinks } from '@/api/notes'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { PathText } from '@/components/common/PathText'
import { buttonClass, iconButtonClass, toneClass } from '@/components/common/styles'
import { ConflictDialog } from '@/components/editor/ConflictDialog'
import { setEditorCompare, useEditorCompare } from '@/components/editor/compare'
import { useKnapDiagnostics } from '@/components/editor/knapValidation'
import { searchNoteNames } from '@/components/editor/noteSearch'
import { PendingDiffDialog } from '@/components/editor/PendingDiffDialog'
import { PropertiesEditor } from '@/components/editor/PropertiesEditor'
import { keyLineOffset } from '@/components/editor/propertyValues'
import type { ScrollTarget } from '@/components/markdown/headings'
import { useNoteSession, type NoteSession } from '@/components/editor/useNoteSession'
import { usePaletteSave } from '@/components/shell/CommandPalette'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { codeMessage, errorMessage, useLanguage, useT } from '@/i18n'
import { pushNotice, resolveTheme, useUi } from '@/lib/store'
import { navigateTo, openNoteByName } from '@/nav'

const CodeEditor = lazy(() => import('@/components/editor/CodeEditor'))
const MarkdownPreview = lazy(() =>
  import('@/components/markdown/MarkdownPreview').then((module) => ({ default: module.MarkdownPreview })),
)

/** 06 5.2: at 1280 px or wider the editor starts split. */
export const SPLIT_MIN_WIDTH = 1280

export type EditorMode = 'edit' | 'split' | 'preview'

export function initialEditorMode(width: number = typeof window === 'undefined' ? 0 : window.innerWidth): EditorMode {
  return width >= SPLIT_MIN_WIDTH ? 'split' : 'edit'
}

/** A heading to scroll to needs a visible preview: edit mode becomes preview, the others stay. */
export function modeShowingPreview(mode: EditorMode): EditorMode {
  return mode === 'edit' ? 'preview' : mode
}

export type MarkdownEditorProps = {
  /** Vault path of the `.md` note. Give the component `key={path}` so a new note starts a new buffer. */
  path: string
  /** Extra buttons for the header (Workspace: new note, web clip, batch import). */
  actions?: ReactNode
  /** `[[Note#Heading]]`: show the preview and scroll it to this heading once the note is drawn (06 3.2). */
  scrollTarget?: ScrollTarget | null
  className?: string
}

function pathParam(search: string): string | null {
  return new URLSearchParams(search).get('path')
}

function guardrailRule(error: unknown): string | null {
  if (!isApiError(error)) return null
  const guardrail = error.details?.guardrail
  if (typeof guardrail !== 'object' || guardrail === null) return null
  const rule = (guardrail as Record<string, unknown>).rule
  return typeof rule === 'string' ? rule : null
}

function isKnapTemplate(path: string): boolean {
  return path.toLowerCase().endsWith('.knap.md')
}

export function MarkdownEditor({ path, actions, scrollTarget = null, className = '' }: MarkdownEditorProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const session = useNoteSession(path)
  const { doc, text, dirty } = session
  const gates = useFeatureGates()
  const dark = useUi((state) => resolveTheme(state.theme)) === 'dark'
  const patching = useIsMutating({ mutationKey: keys.noteFile(path) }) > 0
  const links = useQuery({
    queryKey: keys.links(path),
    queryFn: ({ signal }) => getNoteLinks(path, signal),
    enabled: doc !== undefined,
  })
  const compare = useEditorCompare(path)
  const [mode, setMode] = useState<EditorMode>(() =>
    scrollTarget === null ? initialEditorMode() : modeShowingPreview(initialEditorMode()),
  )
  // A new heading request for the open note (the same note linked again) also brings the preview up.
  const [seenScrollKey, setSeenScrollKey] = useState(scrollTarget?.key ?? null)
  if ((scrollTarget?.key ?? null) !== seenScrollKey) {
    setSeenScrollKey(scrollTarget?.key ?? null)
    if (scrollTarget !== null) setMode(modeShowingPreview(mode))
  }
  const [propertiesOpen, setPropertiesOpen] = useState(true)
  const [pendingOpen, setPendingOpen] = useState(false)
  const [trashOpen, setTrashOpen] = useState(false)
  const editorHost = useRef<HTMLDivElement>(null)
  const previewHost = useRef<HTMLDivElement>(null)

  const knap = isKnapTemplate(path)
  const diagnostics = useKnapDiagnostics(text, knap && doc !== undefined && gates.templateValidate === null)
  const writeBlocked = gates.write
  const editorReadOnly = writeBlocked !== null || patching

  // Mod-s, the button and the palette's "note.save" share one save action.
  const latestSave = useRef(session.save)
  useEffect(() => {
    latestSave.current = session.save
  })
  const saveNow = useCallback(() => latestSave.current(), [])
  usePaletteSave(dirty && writeBlocked === null ? saveNow : null)

  // 06 5.2: confirm before leaving with unsaved text.
  const skipBlock = useRef(false)
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty &&
      !skipBlock.current &&
      (currentLocation.pathname !== nextLocation.pathname ||
        pathParam(currentLocation.search) !== pathParam(nextLocation.search)),
  )
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent): void => {
      event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const revealKey = (key: string): void => {
    const offset = keyLineOffset(text, key)
    if (offset === null) return
    if (mode === 'preview') setMode('edit')
    void import('@/components/editor/CodeEditor').then(({ revealOffset }) => {
      setTimeout(() => {
        if (editorHost.current !== null) revealOffset(editorHost.current, offset)
      }, 0)
    })
  }

  const openLink = (target: string, subpath: string | null): void => {
    if (target === '' && subpath !== null) {
      const headings = previewHost.current?.querySelectorAll('h1, h2, h3, h4, h5, h6') ?? []
      const heading = [...headings].find((element) => element.textContent?.trim() === subpath.trim())
      heading?.scrollIntoView()
      return
    }
    void openNoteByName(target, path, subpath)
  }
  const outlinks = links.data?.outlinks
  const noteExists = useCallback(
    (target: string): boolean | undefined => {
      const link = outlinks?.find((item) => item.name === target)
      return link === undefined ? undefined : link.path !== null
    },
    [outlinks],
  )

  const onTrash = (): void => {
    session.trash.mutate(undefined, {
      onSuccess: (result) => {
        skipBlock.current = true
        setTrashOpen(false)
        pushNotice('success', t('editor.trashed', { path: result.trashed_to }))
        navigateTo('/workspace')
        client.removeQueries({ queryKey: keys.noteFile(path) })
      },
      onError: (error) => pushNotice('critical', errorMessage(language, error)),
    })
  }

  const statusText = session.saving ? t('editor.saving') : dirty ? t('editor.unsaved') : t('editor.saved')
  const canSave = doc !== undefined && doc.read_only === null && writeBlocked === null && !session.saving
  const header = (
    <header className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
      <PathText value={path} className="min-w-0 text-sm" />
      {doc !== undefined && (
        <span className={`text-xs ${dirty ? 'text-warning' : 'text-muted'}`} role="status" aria-live="polite">
          {statusText}
        </span>
      )}
      <div className="ml-auto flex flex-wrap items-center gap-1">
        {actions}
        {doc !== undefined && doc.read_only === null && (
          <>
            <ModeSwitch mode={mode} onChange={setMode} />
            <button
              type="button"
              className={buttonClass.primary}
              disabled={!canSave || !dirty}
              title={writeBlocked ?? undefined}
              onClick={() => session.save()}
            >
              <Save size={14} aria-hidden="true" />
              {t('editor.save')}
            </button>
          </>
        )}
        {doc !== undefined && (
          <button
            type="button"
            className={iconButtonClass}
            disabled={writeBlocked !== null}
            aria-label={t('editor.trash')}
            title={writeBlocked ?? t('editor.trash')}
            onClick={() => setTrashOpen(true)}
          >
            <Trash2 size={16} aria-hidden="true" />
          </button>
        )}
      </div>
    </header>
  )

  let body: ReactNode
  if (doc === undefined) {
    if (session.query.isPending) body = <p className="p-4 text-sm text-muted">{t('common.loading')}</p>
    else if (session.missing) body = <EmptyState title={t('editor.notFound', { path })} />
    else body = <ErrorPanel className="m-4" error={session.query.error} onRetry={() => void session.query.refetch()} />
  } else if (doc.read_only !== null || doc.text === null) {
    body = (
      <div className="flex flex-col gap-2 p-4">
        <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="note">
          {doc.read_only === 'too_large' ? t('editor.readOnlyTooLarge') : t('editor.readOnlyEncoding')}
        </p>
        <PathText value={path} className="text-sm" />
      </div>
    )
  } else {
    const propertiesReason = writeBlocked ?? (dirty ? t('editor.saveFirst') : null)
    body = (
      <div className="flex min-h-0 flex-1 flex-col">
        <Banners session={session} onViewPending={() => setPendingOpen(true)} />
        <section className="border-b border-border px-3 py-2">
          <button
            type="button"
            className="flex items-center gap-1 text-sm font-medium text-fg"
            aria-expanded={propertiesOpen}
            onClick={() => setPropertiesOpen((open) => !open)}
          >
            {propertiesOpen ? (
              <ChevronDown size={14} aria-hidden="true" />
            ) : (
              <ChevronRight size={14} aria-hidden="true" />
            )}
            {t('editor.properties')}
          </button>
          {propertiesOpen && (
            <PropertiesEditor className="mt-2" doc={doc} readOnlyReason={propertiesReason} onRevealKey={revealKey} />
          )}
        </section>
        <div className="flex min-h-0 flex-1">
          <div
            ref={editorHost}
            className={`min-h-0 min-w-0 flex-1 overflow-auto ${mode === 'preview' ? 'hidden' : ''}`}
            aria-label={t('editor.textLabel')}
          >
            <Suspense fallback={<p className="p-4 text-sm text-muted">{t('common.loading')}</p>}>
              <CodeEditor
                value={text}
                onChange={session.edit}
                language={knap ? 'knap' : 'markdown'}
                dark={dark}
                readOnly={editorReadOnly}
                searchNotes={searchNoteNames}
                onSave={saveNow}
                diagnostics={diagnostics}
                className="h-full"
              />
            </Suspense>
          </div>
          {mode !== 'edit' && (
            <div
              ref={previewHost}
              className="min-h-0 min-w-0 flex-1 overflow-auto border-l border-border px-4 py-3"
              aria-label={t('editor.previewLabel')}
            >
              <Suspense fallback={<p className="text-sm text-muted">{t('common.loading')}</p>}>
                <MarkdownPreview
                  source={text}
                  variant="note"
                  onOpenNote={openLink}
                  noteExists={noteExists}
                  scrollTarget={scrollTarget}
                />
              </Suspense>
            </div>
          )}
          {compare !== null && (
            <aside
              className="flex min-h-0 min-w-0 flex-1 flex-col border-l border-border"
              aria-label={t('editor.compareLabel')}
            >
              <div className="flex items-center gap-2 border-b border-border px-3 py-1.5 text-xs text-muted">
                <span className="flex-1">
                  {compare.kind === 'disk' ? t('editor.compareDisk') : t('editor.compareProposed')}
                </span>
                <button
                  type="button"
                  className={iconButtonClass}
                  aria-label={t('editor.closeCompare')}
                  onClick={() => setEditorCompare(null)}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>
              <pre className="min-h-0 flex-1 overflow-auto p-3 font-mono text-xs whitespace-pre-wrap">
                {compare.text}
              </pre>
            </aside>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className={`lsb-markdown-editor flex min-h-0 flex-col ${className}`}>
      {header}
      {body}
      <ConflictDialog
        open={session.conflict !== null}
        current={session.conflict?.current ?? null}
        mine={text}
        mode={session.conflict?.mode}
        busy={session.saving}
        onLoadDisk={session.loadDisk}
        onMerge={session.mergeManually}
        onOverwrite={session.overwrite}
        onRecreate={session.recreate}
        onDiscard={session.discard}
        onClose={session.closeConflict}
      />
      {pendingOpen && doc?.generated?.pending_id !== undefined && doc.generated.pending_id !== null && (
        <PendingDiffDialog pendingId={doc.generated.pending_id} onClose={() => setPendingOpen(false)} />
      )}
      <Dialog
        open={trashOpen}
        onClose={() => setTrashOpen(false)}
        title={t('editor.trashTitle')}
        size="sm"
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setTrashOpen(false)}>
              {t('common.cancel')}
            </button>
            <button type="button" className={buttonClass.danger} disabled={session.trash.isPending} onClick={onTrash}>
              {t('editor.trash')}
            </button>
          </>
        }
      >
        <p className="text-sm">{t('editor.trashConfirm', { path })}</p>
        {dirty && <p className="mt-2 text-sm text-critical">{t('editor.trashDirty')}</p>}
      </Dialog>
      <Dialog
        open={blocker.state === 'blocked'}
        onClose={() => blocker.reset?.()}
        title={t('editor.leaveTitle')}
        size="sm"
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => blocker.reset?.()}>
              {t('editor.stay')}
            </button>
            <button type="button" className={buttonClass.danger} onClick={() => blocker.proceed?.()}>
              {t('editor.leave')}
            </button>
          </>
        }
      >
        <p className="text-sm">{t('editor.leaveBody')}</p>
      </Dialog>
    </div>
  )
}

function ModeSwitch({ mode, onChange }: { mode: EditorMode; onChange: (mode: EditorMode) => void }) {
  const t = useT()
  const items = [
    { id: 'edit', label: t('editor.modeEdit'), Icon: PencilLine },
    { id: 'split', label: t('editor.modeSplit'), Icon: Columns2 },
    { id: 'preview', label: t('editor.modePreview'), Icon: Eye },
  ] as const
  return (
    <div role="group" aria-label={t('editor.modeLabel')} className="inline-flex rounded-md border border-border">
      {items.map(({ id, label, Icon }) => (
        <button
          key={id}
          type="button"
          aria-pressed={mode === id}
          title={label}
          aria-label={label}
          className={`inline-flex size-8 items-center justify-center ${mode === id ? 'bg-surface-alt text-fg' : 'text-muted hover:text-fg'}`}
          onClick={() => onChange(id)}
        >
          <Icon size={14} aria-hidden="true" />
        </button>
      ))}
    </div>
  )
}

function Banner({ tone, children }: { tone: 'info' | 'warning' | 'critical'; children: ReactNode }) {
  return (
    <div className={`flex flex-wrap items-center gap-2 border-b px-3 py-1.5 text-sm ${toneClass[tone]}`} role="status">
      {tone !== 'info' && <TriangleAlert size={14} className="shrink-0" aria-hidden="true" />}
      {children}
    </div>
  )
}

/** The status banners of 06 5.2. */
function Banners({ session, onViewPending }: { session: NoteSession; onViewPending: () => void }) {
  const t = useT()
  const language = useLanguage()
  const { doc, saveError } = session
  if (doc === undefined) return null
  const rule = guardrailRule(saveError)
  const requestId = isApiError(saveError) ? saveError.requestId : null
  return (
    <>
      {doc.fm_state === 'error' && (
        <Banner tone="warning">
          {t('editor.fmError', {
            reason: doc.fm_error === null ? '' : codeMessage(language, 'error', doc.fm_error),
          })}
        </Banner>
      )}
      {doc.generated !== null && (
        <Banner tone="info">
          <span>{t('editor.generated', { generator: doc.generated.generated_by })}</span>
          {doc.generated.pending_id !== null && (
            <button type="button" className={buttonClass.ghost} onClick={onViewPending}>
              {t('editor.viewPending')}
            </button>
          )}
        </Banner>
      )}
      {session.removed && <Banner tone="warning">{t('editor.removed')}</Banner>}
      {!session.removed && session.externalChange && (
        <Banner tone="warning">
          <span>{t('editor.diskChanged')}</span>
          <button type="button" className={buttonClass.ghost} onClick={session.showExternalDiff}>
            {t('editor.viewDiff')}
          </button>
        </Banner>
      )}
      {saveError !== null && (
        <Banner tone="critical">
          <span>{t('editor.saveFailed', { reason: errorMessage(language, saveError) })}</span>
          {rule !== null && <span className="font-mono text-xs">{t('editor.guardrailRule', { rule })}</span>}
          {requestId !== null && (
            <span className="font-mono text-xs text-muted">{t('common.requestId', { id: requestId })}</span>
          )}
        </Banner>
      )}
    </>
  )
}

export default MarkdownEditor
