// Workspace (06 6.2): files and search on the left, the note editor in the
// middle and the open note's links on the right. URL: ?path= (vault .md
// path) and ?q= (search text). `[[Note#Heading]]` arrives as router state
// ({ heading }, nav.ts openNote) and scrolls the preview once.

import { FilePlus2, FileText, Globe, Upload } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useLocation, useSearchParams } from 'react-router'
import { EmptyState } from '@/components/common/EmptyState'
import { Tabs } from '@/components/common/Tabs'
import { iconButtonClass } from '@/components/common/styles'
import { MarkdownEditor } from '@/components/editor/MarkdownEditor'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { FileTree } from '@/components/workspace/FileTree'
import { LinkPanel } from '@/components/workspace/LinkPanel'
import { SearchPanel } from '@/components/workspace/SearchPanel'
import { useT } from '@/i18n'
import { setUi } from '@/lib/store'
import { headingOf } from '@/nav'

type SideTab = 'files' | 'search'

function CaptureActions() {
  const t = useT()
  const gates = useFeatureGates()
  const actions = [
    {
      id: 'new',
      label: t('workspace.newNote'),
      Icon: FilePlus2,
      gate: gates.quickCapture,
      open: () => setUi({ modal: { kind: 'quickCapture' } }),
    },
    {
      id: 'clip',
      label: t('workspace.webClip'),
      Icon: Globe,
      gate: gates.webClip,
      open: () => setUi({ modal: { kind: 'webClip' } }),
    },
    {
      id: 'import',
      label: t('workspace.batchImport'),
      Icon: Upload,
      gate: gates.batchImport,
      open: () => setUi({ modal: { kind: 'batchImport' } }),
    },
  ] as const
  return (
    <>
      {actions.map(({ id, label, Icon, gate, open }) => (
        <button
          key={id}
          type="button"
          className={iconButtonClass}
          aria-label={label}
          title={gate ?? label}
          disabled={gate !== null}
          onClick={open}
        >
          <Icon size={16} aria-hidden="true" />
        </button>
      ))}
    </>
  )
}

export function Component() {
  const t = useT()
  const [params] = useSearchParams()
  const path = params.get('path')
  const query = params.get('q') ?? ''
  const location = useLocation()
  const heading = headingOf(location.state)
  // Each visit has its own location key, so opening the same heading again scrolls again.
  const scrollTarget = useMemo(
    () => (heading === null ? null : { heading, key: location.key }),
    [heading, location.key],
  )
  const [tab, setTab] = useState<SideTab>(query === '' ? 'files' : 'search')
  // A new ?q= (palette "note.search") switches to the search tab.
  const [seenQuery, setSeenQuery] = useState(query)
  if (query !== seenQuery) {
    setSeenQuery(query)
    if (query !== '') setTab('search')
  }

  return (
    <div className="flex h-full min-h-0">
      <aside className="flex w-72 shrink-0 flex-col border-r border-border" aria-label={t('workspace.sidebar')}>
        <Tabs
          label={t('workspace.sidebar')}
          items={[
            { id: 'files', label: t('workspace.filesTab') },
            { id: 'search', label: t('workspace.searchTab') },
          ]}
          value={tab}
          onChange={(id) => setTab(id === 'search' ? 'search' : 'files')}
          className="flex min-h-0 flex-1 flex-col"
          panelClassName="min-h-0 flex-1 overflow-auto"
        >
          {tab === 'files' ? <FileTree selected={path} /> : <SearchPanel key={query} initialQuery={query} />}
        </Tabs>
      </aside>
      <main className="flex min-h-0 min-w-0 flex-1 flex-col">
        {path === null ? (
          <>
            <div className="flex justify-end gap-1 border-b border-border px-3 py-2">
              <CaptureActions />
            </div>
            <EmptyState icon={FileText} title={t('workspace.noNote')} description={t('workspace.noNoteHint')} />
          </>
        ) : (
          <MarkdownEditor
            key={path}
            path={path}
            actions={<CaptureActions />}
            scrollTarget={scrollTarget}
            className="h-full"
          />
        )}
      </main>
      {path !== null && (
        <aside className="w-80 shrink-0 overflow-auto border-l border-border" aria-label={t('workspace.linkPanel')}>
          <LinkPanel key={path} path={path} />
        </aside>
      )}
    </div>
  )
}
