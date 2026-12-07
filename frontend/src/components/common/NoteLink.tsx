import type { MouseEvent, ReactNode } from 'react'
import { linkClass } from '@/components/common/styles'
import { useT } from '@/i18n'
import { canvasUrl, openNoteByName, openVaultPath, workspaceUrl } from '@/nav'

export type NoteLinkProps = {
  /** Text shown when there are no children; also the wikilink target when `path` is undefined. */
  name: string
  /**
   * string: a known vault path (.md opens in Workspace, .canvas in Lineage).
   * null: the link is broken or ambiguous and is drawn as unresolved.
   * undefined: resolve `name` with GET /api/notes/resolve when clicked.
   */
  path?: string | null
  /** The note that holds the link, for `[[#heading]]` targets (06 3.2). */
  from?: string
  children?: ReactNode
  className?: string
}

function isPlainClick(event: MouseEvent): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
}

/** A link to a note. Opening always goes through nav.ts. */
export function NoteLink({ name, path, from, children, className = '' }: NoteLinkProps) {
  const t = useT()
  const label = children ?? name

  if (path === null) {
    return (
      <span
        className={`text-muted underline decoration-dotted underline-offset-2 ${className}`}
        title={t('noteLink.unresolved')}
        data-unresolved="true"
      >
        {label}
      </span>
    )
  }

  if (path === undefined) {
    return (
      <button
        type="button"
        className={`${linkClass} text-left ${className}`}
        onClick={() => void openNoteByName(name, from)}
      >
        {label}
      </button>
    )
  }

  const href = path.toLowerCase().endsWith('.canvas') ? canvasUrl(path) : workspaceUrl(path)
  return (
    <a
      href={href}
      className={`${linkClass} ${className}`}
      title={path}
      onClick={(event) => {
        if (!isPlainClick(event)) return
        event.preventDefault()
        openVaultPath(path)
      }}
    >
      {label}
    </a>
  )
}
