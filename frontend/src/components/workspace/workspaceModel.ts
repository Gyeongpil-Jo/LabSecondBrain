// Pure helpers of the Workspace panels (06 6.2).

import type { Backlink, Json, LinkKind, TreeFile } from '@/api/types'

export type TreeFolder = { name: string; path: string; folders: TreeFolder[]; files: TreeFile[] }

function compareNames(a: string, b: string): number {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' })
}

/** Builds the folder tree of GET /api/notes/tree; folders and files are sorted by name. */
export function buildTree(folders: readonly string[], items: readonly TreeFile[]): TreeFolder {
  const root: TreeFolder = { name: '', path: '', folders: [], files: [] }
  const byPath = new Map<string, TreeFolder>([['', root]])
  const ensure = (path: string): TreeFolder => {
    const existing = byPath.get(path)
    if (existing !== undefined) return existing
    const slash = path.lastIndexOf('/')
    const parent = ensure(slash < 0 ? '' : path.slice(0, slash))
    const folder: TreeFolder = { name: path.slice(slash + 1), path, folders: [], files: [] }
    parent.folders.push(folder)
    byPath.set(path, folder)
    return folder
  }
  for (const folder of folders) if (folder !== '') ensure(folder.replace(/\/+$/, ''))
  for (const item of items) {
    const slash = item.path.lastIndexOf('/')
    ensure(slash < 0 ? '' : item.path.slice(0, slash)).files.push(item)
  }
  const sort = (folder: TreeFolder): void => {
    folder.folders.sort((a, b) => compareNames(a.name, b.name))
    folder.files.sort((a, b) =>
      compareNames(a.path.slice(a.path.lastIndexOf('/') + 1), b.path.slice(b.path.lastIndexOf('/') + 1)),
    )
    folder.folders.forEach(sort)
  }
  sort(root)
  return root
}

export type SnippetPart = { text: string; mark: boolean }

const MARK_START = ''
const MARK_END = ''

/** Splits a search snippet at the U+E000–U+E001 match markers (06 6.2); no HTML is parsed. */
export function splitSnippet(snippet: string): SnippetPart[] {
  const parts: SnippetPart[] = []
  let rest = snippet
  while (rest !== '') {
    const start = rest.indexOf(MARK_START)
    if (start < 0) {
      parts.push({ text: rest, mark: false })
      break
    }
    if (start > 0) parts.push({ text: rest.slice(0, start), mark: false })
    const end = rest.indexOf(MARK_END, start + 1)
    const stop = end < 0 ? rest.length : end
    const marked = rest.slice(start + 1, stop)
    if (marked !== '') parts.push({ text: marked, mark: true })
    rest = end < 0 ? '' : rest.slice(end + 1)
  }
  return parts
}

/** A property-search value typed as text: numbers and true/false keep their YAML meaning. */
export function parseFilterValue(input: string): Json {
  const text = input.trim()
  if (text === 'true') return true
  if (text === 'false') return false
  if (text !== '' && /^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(text) && !/^-?0\d/.test(text)) {
    const value = Number(text)
    if (Number.isFinite(value)) return value
  }
  return text
}

export type BacklinkGroup = { kind: LinkKind; field: string | null; items: Backlink[] }

const KIND_ORDER: readonly LinkKind[] = ['property', 'body', 'embed']

/** Backlinks grouped by kind, property links additionally by field (06 6.2). */
export function groupBacklinks(backlinks: readonly Backlink[]): BacklinkGroup[] {
  const groups = new Map<string, BacklinkGroup>()
  for (const link of backlinks) {
    const field = link.kind === 'property' ? link.field : null
    const id = `${link.kind}\u0000${field ?? ''}`
    let group = groups.get(id)
    if (group === undefined) {
      group = { kind: link.kind, field, items: [] }
      groups.set(id, group)
    }
    group.items.push(link)
  }
  return [...groups.values()].sort(
    (a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind) || compareNames(a.field ?? '', b.field ?? ''),
  )
}
