// Lineage layout and highlighting (06 8.1, 8.2). Pure: no React, no React Flow.

import { Graph, layout } from '@dagrejs/dagre'

/** Box of one lineage node; the server layout of a lineage export uses the same size (05 5.4). */
export const LINEAGE_NODE_WIDTH = 320
export const LINEAGE_NODE_HEIGHT = 140
export const LINEAGE_RANK_GAP = 120
export const LINEAGE_NODE_GAP = 40
/** Above this many nodes dagre is too slow (2,000 nodes took 15 s), so the column layout is used. (검토 필요) */
export const DAGRE_NODE_LIMIT = 600

export type XY = { x: number; y: number }
/** `name` orders a column in the simple layout; it defaults to the basename of `id`. */
export type LayoutNode = { id: string; column: number; name?: string }
export type LayoutEdge = { source: string; target: string }
export type LayoutOptions = { width?: number; height?: number; rankGap?: number; nodeGap?: number }

const ANCHOR_ID = '\u0000lineage-anchor'

type Resolved = Required<LayoutOptions>

function resolveOptions(opts: LayoutOptions = {}): Resolved {
  return {
    width: opts.width ?? LINEAGE_NODE_WIDTH,
    height: opts.height ?? LINEAGE_NODE_HEIGHT,
    rankGap: opts.rankGap ?? LINEAGE_RANK_GAP,
    nodeGap: opts.nodeGap ?? LINEAGE_NODE_GAP,
  }
}

/** True when layoutLineage() uses the simple column layout for this many nodes. */
export function usesSimpleLayout(nodeCount: number): boolean {
  return nodeCount > DAGRE_NODE_LIMIT
}

function basename(path: string): string {
  const name = path.slice(path.lastIndexOf('/') + 1)
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(0, dot) : name
}

function sortKey(node: LayoutNode): string {
  return (node.name ?? basename(node.id)).normalize('NFC').toLowerCase()
}

function compareByName(a: LayoutNode, b: LayoutNode): number {
  const ka = sortKey(a)
  const kb = sortKey(b)
  if (ka !== kb) return ka < kb ? -1 : 1
  if (a.id === b.id) return 0
  return a.id < b.id ? -1 : 1
}

/**
 * The simple layout used above DAGRE_NODE_LIMIT and by the server's export fallback:
 * x = column × (width + rankGap), y = row × (height + nodeGap), rows by name within a column.
 */
export function layoutByColumn(nodes: readonly LayoutNode[], opts?: LayoutOptions): Record<string, XY> {
  const { width, height, rankGap, nodeGap } = resolveOptions(opts)
  const columns = new Map<number, LayoutNode[]>()
  for (const node of nodes) {
    const list = columns.get(node.column)
    if (list) list.push(node)
    else columns.set(node.column, [node])
  }
  const positions: Record<string, XY> = {}
  for (const [column, list] of columns) {
    list.sort(compareByName)
    list.forEach((node, row) => {
      positions[node.id] = { x: column * (width + rankGap), y: row * (height + nodeGap) }
    })
  }
  return positions
}

/**
 * Layered left-to-right layout whose ranks are the lineage columns (06 8.2). An invisible anchor
 * has an edge with minlen column + 1 to every node, and each real edge has minlen equal to the
 * column distance, so every node sits on the rank of its column. Edges whose parent is not in an
 * earlier column (01 5 forbids them) are left out of the layout; they are still drawn.
 */
export function layoutLineage(
  nodes: { id: string; column: number; name?: string }[],
  edges: { source: string; target: string }[],
  opts?: LayoutOptions,
): Record<string, XY> {
  if (usesSimpleLayout(nodes.length)) return layoutByColumn(nodes, opts)
  const { width, height, rankGap, nodeGap } = resolveOptions(opts)
  const graph = new Graph()
  graph.setGraph({ rankdir: 'LR', ranksep: rankGap, nodesep: nodeGap })
  graph.setDefaultEdgeLabel(() => ({}))
  graph.setNode(ANCHOR_ID, { width: 0, height: 0 })
  const columnOf = new Map<string, number>()
  for (const node of nodes) {
    columnOf.set(node.id, node.column)
    graph.setNode(node.id, { width, height })
    graph.setEdge(ANCHOR_ID, node.id, { minlen: node.column + 1 })
  }
  for (const edge of edges) {
    const from = columnOf.get(edge.source)
    const to = columnOf.get(edge.target)
    if (from === undefined || to === undefined || from >= to) continue
    graph.setEdge(edge.source, edge.target, { minlen: to - from })
  }
  layout(graph)

  const positions: Record<string, XY> = {}
  for (const node of nodes) {
    const placed = graph.node(node.id) as { x: number; y: number }
    // dagre gives centres; React Flow and JSON Canvas use the top-left corner.
    positions[node.id] = { x: placed.x - width / 2, y: placed.y - height / 2 }
  }
  return positions
}

/** The highlighted part of the graph for one selected node (06 8.1). */
export type Lineage = {
  ancestors: ReadonlySet<string>
  descendants: ReadonlySet<string>
  /** The selected node and both sets. */
  nodes: ReadonlySet<string>
  /** True when the edge stays on the upstream side or on the downstream side; sibling branches stay off. */
  hasEdge: (edge: LayoutEdge) => boolean
}

function adjacency(edges: readonly LayoutEdge[], downward: boolean): Map<string, string[]> {
  const map = new Map<string, string[]>()
  for (const edge of edges) {
    const from = downward ? edge.source : edge.target
    const to = downward ? edge.target : edge.source
    const list = map.get(from)
    if (list) list.push(to)
    else map.set(from, [to])
  }
  return map
}

/** Every node reachable from `start` in one direction, without `start`; safe on cycles. */
function reach(start: string, edges: readonly LayoutEdge[], downward: boolean): Set<string> {
  const next = adjacency(edges, downward)
  const seen = new Set<string>()
  const queue = [start]
  for (let head = 0; head < queue.length; head += 1) {
    for (const neighbour of next.get(queue[head] ?? '') ?? []) {
      if (neighbour === start || seen.has(neighbour)) continue
      seen.add(neighbour)
      queue.push(neighbour)
    }
  }
  return seen
}

/** Builds the highlight from known ancestor and descendant lists (GET /api/lineage/trace). */
export function lineageFromSets(id: string, ancestors: Iterable<string>, descendants: Iterable<string>): Lineage {
  const up = new Set(ancestors)
  const down = new Set(descendants)
  const upSide = new Set([id, ...up])
  const downSide = new Set([id, ...down])
  return {
    ancestors: up,
    descendants: down,
    nodes: new Set([...upSide, ...downSide]),
    hasEdge: (edge) =>
      (upSide.has(edge.source) && upSide.has(edge.target)) || (downSide.has(edge.source) && downSide.has(edge.target)),
  }
}

/** The immediate highlight from the drawn edges (cycle-safe BFS both ways) until the trace arrives. */
export function lineageOf(id: string, edges: readonly LayoutEdge[]): Lineage {
  return lineageFromSets(id, reach(id, edges, false), reach(id, edges, true))
}
