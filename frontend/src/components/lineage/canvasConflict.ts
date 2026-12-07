// Helpers for the canvas save errors of 06 8.4: the counts shown for 409 write_conflict and the
// violations of 422 canvas_invalid.

import type { CanvasViolation } from '@/api/types'
import type { CanvasDocument } from '@/lib/canvasFlow'

export type ElementCounts = { added: number; removed: number; changed: number }
export type ConflictCounts = { nodes: ElementCounts; edges: ElementCounts }
/** `details.current` of a canvas 409 write_conflict; null when the file is gone (05 1.3). */
export type CanvasConflictCurrent = { sha256: string; document: CanvasDocument } | null

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** JSON equality that ignores object key order. */
export function jsonEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (Array.isArray(a) || Array.isArray(b)) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((item, i) => jsonEqual(item, b[i]))
  }
  if (!isRecord(a) || !isRecord(b)) return false
  const keys = Object.keys(a)
  return (
    keys.length === Object.keys(b).length &&
    keys.every((key) => Object.prototype.hasOwnProperty.call(b, key) && jsonEqual(a[key], b[key]))
  )
}

function byId(list: unknown): Map<string, unknown> {
  const map = new Map<string, unknown>()
  if (!Array.isArray(list)) return map
  for (const item of list) {
    if (isRecord(item) && typeof item.id === 'string' && !map.has(item.id)) map.set(item.id, item)
  }
  return map
}

/** Elements of `mine` compared by id with `disk`: added (only mine), removed (only disk), changed. */
export function compareElements(mine: unknown, disk: unknown): ElementCounts {
  const left = byId(mine)
  const right = byId(disk)
  let added = 0
  let changed = 0
  for (const [id, item] of left) {
    if (!right.has(id)) added += 1
    else if (!jsonEqual(item, right.get(id))) changed += 1
  }
  const removed = [...right.keys()].filter((id) => !left.has(id)).length
  return { added, removed, changed }
}

export function conflictCounts(mine: CanvasDocument, disk: CanvasDocument): ConflictCounts {
  return { nodes: compareElements(mine.nodes, disk.nodes), edges: compareElements(mine.edges, disk.edges) }
}

/** Reads `details.current` of a 409 write_conflict. */
export function conflictCurrent(details: Record<string, unknown> | null): CanvasConflictCurrent {
  const current = details?.current
  if (!isRecord(current) || typeof current.sha256 !== 'string' || !isRecord(current.document)) return null
  return { sha256: current.sha256, document: current.document as CanvasDocument }
}

/** Reads `details.violations` of a 422 canvas_invalid. */
export function violationsOf(details: Record<string, unknown> | null): CanvasViolation[] {
  const list = details?.violations
  return Array.isArray(list) ? list.filter(isRecord).map((item) => item as CanvasViolation) : []
}
