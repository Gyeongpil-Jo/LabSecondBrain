// "파일" tab of the Workspace (06 6.2): GET /api/notes/tree. Folders start
// collapsed and only expanded folders render their children.

import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, FileText, Folder, Network, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { keys } from '@/api/keys'
import { getNoteTree } from '@/api/notes'
import type { TreeFile } from '@/api/types'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buildTree, type TreeFolder } from '@/components/workspace/workspaceModel'
import { useT } from '@/i18n'
import { openVaultPath } from '@/nav'

export type FileTreeProps = {
  /** The open note, highlighted in the tree. */
  selected: string | null
}

export function FileTree({ selected }: FileTreeProps) {
  const t = useT()
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const tree = useQuery({ queryKey: keys.noteTree(), queryFn: ({ signal }) => getNoteTree(undefined, signal) })
  if (tree.isPending) return <p className="p-3 text-sm text-muted">{t('common.loading')}</p>
  if (tree.isError) return <ErrorPanel className="m-3" error={tree.error} onRetry={() => void tree.refetch()} />
  if (tree.data.items.length === 0) return <EmptyState title={t('workspace.treeEmpty')} />
  const root = buildTree(tree.data.folders, tree.data.items)
  const toggle = (path: string): void =>
    setExpanded((previous) => {
      const next = new Set(previous)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  return (
    <div className="flex flex-col">
      {tree.data.truncated && (
        <p className="border-b border-border bg-warning/10 px-3 py-1.5 text-xs" role="note">
          {t('workspace.treeTruncated')}
        </p>
      )}
      <ul role="tree" aria-label={t('workspace.filesTab')} className="py-1 text-sm">
        <FolderChildren folder={root} expanded={expanded} onToggle={toggle} selected={selected} />
      </ul>
    </div>
  )
}

type ChildrenProps = {
  folder: TreeFolder
  expanded: ReadonlySet<string>
  onToggle: (path: string) => void
  selected: string | null
}

function FolderChildren({ folder, expanded, onToggle, selected }: ChildrenProps) {
  return (
    <>
      {folder.folders.map((child) => {
        const open = expanded.has(child.path)
        return (
          <li key={child.path} role="treeitem" aria-expanded={open} aria-selected={false}>
            <button
              type="button"
              className="flex w-full items-center gap-1 py-1 pr-2 pl-2 text-left hover:bg-surface-alt"
              onClick={() => onToggle(child.path)}
            >
              {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
              <Folder size={14} className="shrink-0 text-muted" aria-hidden="true" />
              <span className="min-w-0 truncate">{child.name}</span>
            </button>
            {open && (
              <ul role="group" className="pl-3">
                <FolderChildren folder={child} expanded={expanded} onToggle={onToggle} selected={selected} />
              </ul>
            )}
          </li>
        )
      })}
      {folder.files.map((file) => (
        <FileItem key={file.path} file={file} selected={file.path === selected} />
      ))}
    </>
  )
}

function FileItem({ file, selected }: { file: TreeFile; selected: boolean }) {
  const t = useT()
  const canvas = file.ext.toLowerCase() === '.canvas'
  const Icon = canvas ? Network : FileText
  return (
    <li role="treeitem" aria-selected={selected}>
      <button
        type="button"
        className={`flex w-full items-center gap-1.5 py-1 pr-2 pl-6 text-left hover:bg-surface-alt ${selected ? 'bg-surface-alt font-medium' : ''}`}
        title={file.path}
        onClick={() => openVaultPath(file.path)}
      >
        <Icon size={14} className="shrink-0 text-muted" aria-hidden="true" />
        <span className="min-w-0 truncate">{file.title || file.name}</span>
        {file.type !== null && <span className="shrink-0 text-xs text-muted">{file.type}</span>}
        {file.generated_by !== null && (
          <span
            className="shrink-0 rounded border border-border px-1 text-[0.65rem] text-muted"
            title={t('workspace.generatedBy', { generator: file.generated_by })}
          >
            {file.generated_by}
          </span>
        )}
        {file.fm_state === 'error' && (
          <TriangleAlert size={12} className="shrink-0 text-warning" aria-label={t('workspace.fmErrorBadge')} />
        )}
      </button>
    </li>
  )
}
