// The only code that opens notes (06 2.1, 3.2). Usable outside React: main.tsx
// binds the router instance once; tests bind a memory router.

import { resolveLink } from '@/api/notes'
import { errorMessage, translate } from '@/i18n'
import { getUi, pushNotice, setUi } from '@/lib/store'

/** The part of a react-router data router that navigation needs. */
export type NavigationTarget = { navigate: (to: string, options?: { state?: unknown }) => unknown }

/** Router state of a Workspace visit that should scroll the preview to a heading (06 3.2, `[[Note#Heading]]`). */
export type WorkspaceRouteState = { heading: string }

let target: NavigationTarget | null = null

/** Registers the router used by openNote() and friends; returns an unbind function. */
export function bindNavigation(router: NavigationTarget): () => void {
  target = router
  return () => {
    if (target === router) target = null
  }
}

/** Navigates within the SPA, with optional router state. Before a router is bound (tests without one) it does nothing. */
export function navigateTo(to: string, state?: unknown): void {
  if (target === null) return
  void (state === undefined ? target.navigate(to) : target.navigate(to, { state }))
}

/** The heading a Workspace visit asks for (router state of openNote), or null. */
export function headingOf(state: unknown): string | null {
  if (typeof state !== 'object' || state === null || !('heading' in state)) return null
  const { heading } = state
  return typeof heading === 'string' && heading.trim() !== '' ? heading : null
}

/** A wikilink subpath as a heading to scroll to: `#^block` references and empty subpaths only open the note. */
function headingTarget(subpath: string | null | undefined): string | null {
  const heading = subpath?.trim() ?? ''
  return heading === '' || heading.startsWith('^') ? null : heading
}

export function workspaceUrl(path: string): string {
  return `/workspace?path=${encodeURIComponent(path)}`
}

export function canvasUrl(path: string): string {
  return `/lineage?canvas=${encodeURIComponent(path)}`
}

function extensionOf(path: string): string {
  const name = path.slice(path.lastIndexOf('/') + 1)
  const dot = name.lastIndexOf('.')
  return dot <= 0 ? '' : name.slice(dot).toLowerCase()
}

/**
 * Opens a vault `.md` path in the Workspace. With a heading the preview scrolls to the first heading
 * with that text once the note is shown (06 3.2); the heading travels as router state, not in the URL.
 */
export function openNote(path: string, heading?: string | null): void {
  const wanted = headingTarget(heading)
  navigateTo(workspaceUrl(path), wanted === null ? undefined : ({ heading: wanted } satisfies WorkspaceRouteState))
}

/** Opens a `.md` note (at `heading`, if given) in the Workspace or a `.canvas` in Lineage; other files are not opened. */
export function openVaultPath(path: string, heading?: string | null): boolean {
  const ext = extensionOf(path)
  if (ext === '.md') openNote(path, heading)
  else if (ext === '.canvas') navigateTo(canvasUrl(path))
  else return false
  return true
}

export type OpenByNameResult =
  { kind: 'note' | 'canvas' | 'file'; path: string } | { kind: 'ambiguous' | 'not_found' | 'error'; path: null }

/**
 * Resolves a wikilink target with GET /api/notes/resolve and opens it (06 3.2).
 * `from` is the note that holds the link; leave it out for links in assistant
 * answers and clip previews. `subpath` is the part after `#` (`[[Note#Heading]]`):
 * a `.md` note opens scrolled to that heading, a `#^block` reference only opens
 * the note. `.md` opens in the Workspace and `.canvas` in Lineage; another file
 * only gets a notice. An ambiguous name opens the note chooser
 * (GET /api/notes/names?kind=any) with the subpath kept in its target; a missing
 * one gets a notice.
 */
export async function openNoteByName(
  linkTarget: string,
  from?: string,
  subpath?: string | null,
): Promise<OpenByNameResult> {
  const language = getUi().language
  let resolution
  try {
    resolution = await resolveLink(linkTarget, from)
  } catch (error) {
    pushNotice('critical', errorMessage(language, error))
    return { kind: 'error', path: null }
  }
  const { path, ambiguous } = resolution
  if (path !== null) {
    const ext = extensionOf(path)
    if (ext === '.md' || ext === '.canvas') {
      openVaultPath(path, subpath)
      return { kind: ext === '.md' ? 'note' : 'canvas', path }
    }
    pushNotice('info', translate(language, 'openNote.notNote', { target: linkTarget, path }))
    return { kind: 'file', path }
  }
  if (ambiguous) {
    pushNotice('warning', translate(language, 'openNote.ambiguous', { target: linkTarget }))
    const heading = headingTarget(subpath)
    setUi({ modal: { kind: 'noteChooser', target: heading === null ? linkTarget : `${linkTarget}#${heading}` } })
    return { kind: 'ambiguous', path: null }
  }
  pushNotice('warning', translate(language, 'openNote.notFound', { target: linkTarget }))
  return { kind: 'not_found', path: null }
}
