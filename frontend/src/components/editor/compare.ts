// A read-only text shown next to the editor of one note: the disk version
// during a manual merge (06 5.4 step 2) or a pending generated version
// ("편집기에서 합치기", step 7). PendingDiffDialog may be opened from the
// notification centre before the note is open, so the request lives outside
// React state in a tiny store keyed by path.

import { useSyncExternalStore } from 'react'

export type EditorCompare = { path: string; kind: 'disk' | 'proposed'; text: string }

let current: EditorCompare | null = null
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) listener()
}

export function setEditorCompare(compare: EditorCompare | null): void {
  current = compare
  emit()
}

export function getEditorCompare(): EditorCompare | null {
  return current
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** The compare text for `path`, or null. */
export function useEditorCompare(path: string): EditorCompare | null {
  const value = useSyncExternalStore(subscribe, getEditorCompare, getEditorCompare)
  return value !== null && value.path === path ? value : null
}
