import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Command } from 'cmdk'
import {
  Bot,
  ClipboardCheck,
  FilePlus,
  FileText,
  GitFork,
  Globe,
  Languages,
  LayoutDashboard,
  ListChecks,
  NotebookPen,
  RefreshCw,
  Save,
  Search,
  Settings,
  SunMoon,
  Table2,
  Upload,
  type LucideIcon,
} from 'lucide-react'
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { useNavigate } from 'react-router'
import { runAudit } from '@/api/audit'
import { keys } from '@/api/keys'
import { suggestNames } from '@/api/notes'
import { rescanPpt } from '@/api/ppt'
import { getTemplates } from '@/api/templates'
import type { JobResponse, NameHit } from '@/api/types'
import { NAME_SUGGEST_DELAY_MS } from '@/components/common/NoteCombobox'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useStatus } from '@/components/shell/useShellData'
import {
  errorMessage,
  localize,
  translate,
  useLanguage,
  useT,
  type Language,
  type MessageKey,
  type PlainMessageKey,
} from '@/i18n'
import { getUi, pushNotice, setUi, toggleLanguage, toggleTheme, useUi } from '@/lib/store'
import { openVaultPath } from '@/nav'

/** 06 2.7. */
export interface PaletteCommand {
  id: string
  label: string
  /** Extra search terms; fixed commands carry their label in both languages. */
  keywords?: string[]
  icon?: LucideIcon
  /** When set the command is shown dimmed with this reason and cannot run. */
  disabledReason?: string
  run: () => void
}

/** Typing this many characters starts the note-name search (06 2.7). */
export const NOTE_QUERY_MIN = 2
const NOTE_LIMIT = 20

// ---------------------------------------------------------------------------
// Save handler registry: the open editor registers its save while it has changes.

let saveHandler: (() => void) | null = null
const saveListeners = new Set<() => void>()

function subscribeSave(listener: () => void): () => void {
  saveListeners.add(listener)
  return () => {
    saveListeners.delete(listener)
  }
}

/** Sets what `note.save` runs; null when there is nothing to save. Returns a function that clears it. */
export function setPaletteSave(handler: (() => void) | null): () => void {
  saveHandler = handler
  for (const listener of saveListeners) listener()
  return () => {
    if (saveHandler === handler) setPaletteSave(null)
  }
}

/** Registers `handler` as the palette's save while the calling component is mounted. */
export function usePaletteSave(handler: (() => void) | null): void {
  useEffect(() => setPaletteSave(handler), [handler])
}

function usePaletteSaveHandler(): (() => void) | null {
  return useSyncExternalStore(
    subscribeSave,
    () => saveHandler,
    () => saveHandler,
  )
}

// ---------------------------------------------------------------------------
// Keyboard and filtering

export function isMacPlatform(): boolean {
  if (typeof navigator === 'undefined') return false
  const platform =
    (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform ?? navigator.platform
  return /mac|iphone|ipad/i.test(platform)
}

/** macOS: ⌘K. Elsewhere: Ctrl+K. Ctrl+K on macOS is the editor's kill-line and is left alone. */
export function isPaletteShortcut(event: KeyboardEvent, mac: boolean = isMacPlatform()): boolean {
  if (event.key.toLowerCase() !== 'k' || event.altKey || event.shiftKey) return false
  return mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey
}

/** Case-insensitive match of the input against the label and every keyword (06 2.7). */
export function filterCommands(commands: readonly PaletteCommand[], query: string): PaletteCommand[] {
  const needle = query.trim().toLowerCase()
  if (needle === '') return [...commands]
  return commands.filter(
    (command) =>
      command.label.toLowerCase().includes(needle) ||
      (command.keywords ?? []).some((keyword) => keyword.toLowerCase().includes(needle)),
  )
}

/** Both languages' text of a message, for keywords. */
function bilingual(key: PlainMessageKey): string[] {
  return [translate('en', key), translate('ko', key)]
}

const PAGES: readonly {
  path: string
  key: Extract<MessageKey, `nav.${string}`>
  id: string
  icon: LucideIcon
}[] = [
  { id: 'nav.overview', path: '/', key: 'nav.overview', icon: LayoutDashboard },
  { id: 'nav.workspace', path: '/workspace', key: 'nav.workspace', icon: NotebookPen },
  { id: 'nav.approvals', path: '/approvals', key: 'nav.approvals', icon: ClipboardCheck },
  { id: 'nav.tables', path: '/tables', key: 'nav.tables', icon: Table2 },
  { id: 'nav.lineage', path: '/lineage', key: 'nav.lineage', icon: GitFork },
  { id: 'nav.assistant', path: '/assistant', key: 'nav.assistant', icon: Bot },
  { id: 'nav.settings', path: '/settings', key: 'nav.settings', icon: Settings },
]

// ---------------------------------------------------------------------------
// Commands

/** The fixed commands of 06 2.7 for the current state; `query` is the palette input. */
export function usePaletteCommands(query: string): PaletteCommand[] {
  const t = useT()
  const language = useLanguage()
  const navigate = useNavigate()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const status = useStatus().data
  const save = usePaletteSaveHandler()
  const templates = useQuery({
    queryKey: keys.templates(),
    queryFn: ({ signal }) => getTemplates(signal),
    enabled: status !== undefined && status.active_profile !== null,
  })
  const onJob = useJobMutation(language)
  const audit = useMutation({ mutationFn: runAudit, ...onJob })
  const rescan = useMutation({ mutationFn: rescanPpt, ...onJob })
  const trimmed = query.trim()

  return useMemo(() => {
    const commands: PaletteCommand[] = PAGES.map((page) => ({
      id: page.id,
      label: t('palette.goTo', { page: t(page.key) }),
      keywords: [...bilingual(page.key), page.path],
      icon: page.icon,
      run: () => void navigate(page.path),
    }))

    commands.push({
      id: 'note.search',
      label: trimmed === '' ? t('palette.noteSearch') : t('palette.noteSearchFor', { query: trimmed }),
      // Searching with the typed text always matches the typed text.
      keywords: [...bilingual('palette.noteSearch'), trimmed],
      icon: Search,
      disabledReason: gates.index ?? undefined,
      run: () => void navigate(trimmed === '' ? '/workspace' : `/workspace?q=${encodeURIComponent(trimmed)}`),
    })
    commands.push({
      id: 'note.save',
      label: t('palette.noteSave'),
      keywords: bilingual('palette.noteSave'),
      icon: Save,
      disabledReason: gates.write ?? (save === null ? t('palette.noteSaveNothing') : undefined),
      run: () => save?.(),
    })
    commands.push({
      id: 'capture.new',
      label: t('palette.captureNew'),
      keywords: bilingual('palette.captureNew'),
      icon: FilePlus,
      disabledReason: gates.quickCapture ?? undefined,
      run: () => setUi({ modal: { kind: 'quickCapture' } }),
    })
    for (const entity of templates.data?.entities ?? []) {
      if (!entity.quick_capture) continue
      commands.push({
        id: `capture.entity:${entity.type}`,
        label: t('palette.captureEntity', { entity: localize(entity.label, language) }),
        keywords: [
          localize(entity.label, 'en'),
          localize(entity.label, 'ko'),
          entity.type,
          ...bilingual('palette.captureNew'),
        ],
        icon: FileText,
        disabledReason: gates.quickCapture ?? undefined,
        run: () => setUi({ modal: { kind: 'quickCapture', form: { kind: 'entity', id: entity.type } } }),
      })
    }
    for (const action of templates.data?.quick_actions ?? []) {
      commands.push({
        id: `action:${action.id}`,
        label: localize(action.title, language),
        keywords: [localize(action.title, 'en'), localize(action.title, 'ko'), action.id],
        icon: ListChecks,
        disabledReason: gates.quickCapture ?? undefined,
        run: () => setUi({ modal: { kind: 'quickCapture', form: { kind: 'action', id: action.id } } }),
      })
    }
    commands.push({
      id: 'clip.new',
      label: t('palette.clipNew'),
      keywords: bilingual('palette.clipNew'),
      icon: Globe,
      disabledReason: gates.webClip ?? undefined,
      run: () => setUi({ modal: { kind: 'webClip' } }),
    })
    commands.push({
      id: 'import.batch',
      label: t('palette.importBatch'),
      keywords: bilingual('palette.importBatch'),
      icon: Upload,
      disabledReason: gates.batchImport ?? undefined,
      run: () => setUi({ modal: { kind: 'batchImport' } }),
    })
    commands.push({
      id: 'audit.run',
      label: t('palette.auditRun'),
      keywords: bilingual('palette.auditRun'),
      icon: ListChecks,
      disabledReason: gates.auditRun ?? undefined,
      run: () => audit.mutate(),
    })
    commands.push({
      id: 'ppt.rescan',
      label: t('palette.pptRescan'),
      keywords: bilingual('palette.pptRescan'),
      icon: RefreshCw,
      disabledReason: gates.pptRescan ?? undefined,
      run: () => rescan.mutate(),
    })
    commands.push({
      id: 'theme.toggle',
      label: t('palette.themeToggle'),
      keywords: bilingual('palette.themeToggle'),
      icon: SunMoon,
      run: toggleTheme,
    })
    commands.push({
      id: 'language.toggle',
      label: t('palette.languageToggle'),
      keywords: bilingual('palette.languageToggle'),
      icon: Languages,
      run: toggleLanguage,
    })
    return commands
    // The mutation objects change identity every render; only their mutate functions matter.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    t,
    language,
    navigate,
    gates.index,
    gates.write,
    gates.quickCapture,
    gates.webClip,
    gates.batchImport,
    gates.auditRun,
    gates.pptRescan,
    save,
    templates.data,
    trimmed,
    client,
    audit.mutate,
    rescan.mutate,
  ])
}

function useJobMutation(language: Language) {
  const client = useQueryClient()
  return {
    onSuccess: ({ job }: JobResponse) => trackJob(client, job, language),
    onError: (error: unknown) => pushNotice('critical', errorMessage(language, error)),
  }
}

// ---------------------------------------------------------------------------
// Component

function CommandItem({ command, onRun }: { command: PaletteCommand; onRun: (command: PaletteCommand) => void }) {
  const Icon = command.icon
  const disabled = command.disabledReason !== undefined
  return (
    <Command.Item
      value={command.id}
      disabled={disabled}
      onSelect={() => onRun(command)}
      title={command.disabledReason}
      className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-50 data-[selected=true]:bg-surface-alt"
    >
      {Icon !== undefined && <Icon size={16} className="shrink-0 text-muted" aria-hidden="true" />}
      <span className="min-w-0 flex-1 truncate">{command.label}</span>
      {disabled && <span className="max-w-[50%] truncate text-xs text-muted">{command.disabledReason}</span>}
    </Command.Item>
  )
}

function NoteItem({ hit, onOpen }: { hit: NameHit; onOpen: (hit: NameHit) => void }) {
  return (
    <Command.Item
      value={`note.open:${hit.path}`}
      onSelect={() => onOpen(hit)}
      className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-surface-alt"
    >
      <FileText size={16} className="shrink-0 text-muted" aria-hidden="true" />
      <span className="min-w-0 truncate">{hit.name}</span>
      <span className="ml-auto min-w-0 truncate text-xs text-muted">{hit.path}</span>
    </Command.Item>
  )
}

/** ⌘K / Ctrl+K palette (06 2.7). The screen filters the fixed commands itself (shouldFilter off). */
export function CommandPalette() {
  const t = useT()
  const open = useUi((state) => state.paletteOpen)
  const [search, setSearch] = useState('')
  const commands = usePaletteCommands(search)
  const gates = useFeatureGates()
  const noteQuery = useDebouncedValue(search.trim(), NAME_SUGGEST_DELAY_MS)
  const searchNotes = open && gates.index === null && noteQuery.length >= NOTE_QUERY_MIN
  const notes = useQuery({
    queryKey: keys.noteNames({ q: noteQuery, limit: NOTE_LIMIT }),
    queryFn: ({ signal }) => suggestNames({ q: noteQuery, limit: NOTE_LIMIT }, signal),
    enabled: searchNotes,
  })

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (!isPaletteShortcut(event)) return
      event.preventDefault()
      setUi({ paletteOpen: !getUi().paletteOpen })
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const setOpen = (next: boolean): void => {
    setUi({ paletteOpen: next })
    if (!next) setSearch('')
  }

  const run = (command: PaletteCommand): void => {
    if (command.disabledReason !== undefined) return
    setOpen(false)
    command.run()
  }

  const openNoteHit = (hit: NameHit): void => {
    setOpen(false)
    openVaultPath(hit.path)
  }

  const visible = filterCommands(commands, search)
  const hits = searchNotes ? (notes.data?.items ?? []) : []

  return (
    <Command.Dialog
      open={open}
      onOpenChange={setOpen}
      label={t('palette.label')}
      shouldFilter={false}
      loop
      overlayClassName="fixed inset-0 z-50 bg-fg/30"
      contentClassName="fixed top-[12vh] left-1/2 z-50 w-[36rem] max-w-[92vw] -translate-x-1/2 rounded-lg border border-border bg-surface text-fg shadow-lg"
    >
      <Command.Input
        value={search}
        onValueChange={setSearch}
        placeholder={t('palette.placeholder')}
        className="w-full border-b border-border bg-transparent px-4 py-3 text-sm text-fg placeholder:text-muted focus:outline-none"
      />
      <Command.List className="max-h-[60vh] overflow-auto p-2">
        {visible.length === 0 && hits.length === 0 && (
          <Command.Empty className="px-2 py-6 text-center text-sm text-muted">{t('palette.empty')}</Command.Empty>
        )}
        {visible.length > 0 && (
          <Command.Group
            heading={t('palette.groupCommands')}
            className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-muted"
          >
            {visible.map((command) => (
              <CommandItem key={command.id} command={command} onRun={run} />
            ))}
          </Command.Group>
        )}
        {searchNotes && (
          <Command.Group
            heading={t('palette.groupNotes')}
            className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-muted"
          >
            {notes.isPending && <Command.Loading>{t('palette.searching')}</Command.Loading>}
            {hits.map((hit) => (
              <NoteItem key={hit.path} hit={hit} onOpen={openNoteHit} />
            ))}
          </Command.Group>
        )}
      </Command.List>
    </Command.Dialog>
  )
}
