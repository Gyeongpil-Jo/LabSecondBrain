// The Lineage toolbar's filter inputs and the LineageFilter they send (05 3.9, 06 8.1).

import type { Box, LineageDirection, LineageFilter } from '@/api/types'
import { LINEAGE_NODE_HEIGHT, LINEAGE_NODE_WIDTH, type XY } from '@/lib/lineageLayout'

export const DEFAULT_DEPTH = 10
export const MIN_DEPTH = 1
export const MAX_DEPTH = 10
export const CANVAS_EXTENSION = '.canvas'

/** What the inputs hold; `root` comes from the URL (06 2.1). */
export type FilterInputs = {
  types: readonly string[]
  /** Comma-separated. */
  statuses: string
  q: string
  direction: LineageDirection
  depth: number
  includePpt: boolean
}

export const EMPTY_FILTER_INPUTS: FilterInputs = {
  types: [],
  statuses: '',
  q: '',
  direction: 'both',
  depth: DEFAULT_DEPTH,
  includePpt: true,
}

function clampDepth(depth: number): number {
  if (!Number.isFinite(depth)) return DEFAULT_DEPTH
  return Math.min(MAX_DEPTH, Math.max(MIN_DEPTH, Math.round(depth)))
}

/** The request filter: empty inputs and server defaults are left out, so equal filters share a query key. */
export function toLineageFilter(inputs: FilterInputs, root: string | null): LineageFilter {
  const filter: LineageFilter = {}
  if (inputs.types.length > 0) filter.types = [...inputs.types]
  const statuses = inputs.statuses
    .split(',')
    .map((status) => status.trim())
    .filter((status) => status !== '')
  if (statuses.length > 0) filter.statuses = statuses
  const q = inputs.q.trim()
  if (q !== '') filter.q = q
  if (root !== null && root !== '') {
    filter.root = root
    if (inputs.direction !== 'both') filter.direction = inputs.direction
    const depth = clampDepth(inputs.depth)
    if (depth !== DEFAULT_DEPTH) filter.depth = depth
  }
  if (!inputs.includePpt) filter.include_ppt = false
  return filter
}

/** A stable string for a filter, used to reset in-memory positions when the filter changes. */
export function filterKey(filter: LineageFilter): string {
  return JSON.stringify(filter)
}

/** The optional export path: trimmed, `.canvas` added when missing, undefined when empty. */
export function exportPath(input: string): string | undefined {
  const path = input.trim()
  if (path === '') return undefined
  return path.toLowerCase().endsWith(CANVAS_EXTENSION) ? path : `${path}${CANVAS_EXTENSION}`
}

/** 06 8.2: every node's box, rounded to integers, so the server keeps the screen layout. */
export function exportPositions(
  positions: Readonly<Record<string, XY>>,
  paths: readonly string[],
): Record<string, Box> {
  const boxes: Record<string, Box> = {}
  for (const path of paths) {
    const position = positions[path] ?? { x: 0, y: 0 }
    boxes[path] = {
      // `+ 0` turns -0 into 0.
      x: Math.round(position.x) + 0,
      y: Math.round(position.y) + 0,
      width: LINEAGE_NODE_WIDTH,
      height: LINEAGE_NODE_HEIGHT,
    }
  }
  return boxes
}
