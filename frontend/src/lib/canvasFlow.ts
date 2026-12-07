// JSON Canvas 1.0 <-> React Flow mapping (06 8.3, 8.4; D-22). Pure: no React, no network.
//
// Lossless save: every flow element keeps the object it was read from in `data.canvas`.
// The screen owns only geometry (x, y, width, height), edge endpoints and sides, plus the
// text, label and colour a user edits (by replacing `data.canvas` with a shallow copy).
// flowToCanvas() writes a geometry key only when the flow value differs from what
// canvasToFlow() drew, so untouched elements come back as the very same objects, unknown
// types and keys survive, and defaults or computed sides are never written.

import { MarkerType, type Edge, type EdgeMarker, type Node } from '@xyflow/react'

export type Side = 'top' | 'right' | 'bottom' | 'left'
export type End = 'none' | 'arrow'

/** A JSON Canvas node as read; unknown keys and types are kept. Values are checked before use. */
export type CanvasNode = {
  id: string
  type: string
  x: number
  y: number
  width: number
  height: number
  color?: string
  [key: string]: unknown
}

export type CanvasEdge = {
  id: string
  fromNode: string
  toNode: string
  fromSide?: Side
  toSide?: Side
  fromEnd?: End
  toEnd?: End
  color?: string
  label?: string
  [key: string]: unknown
}

/** The parsed `.canvas` document (05 3.10 `document`): a plain JSON object. */
export type CanvasDocument = {
  nodes?: CanvasNode[]
  edges?: CanvasEdge[]
  [key: string]: unknown
}

export const CANVAS_FLOW_TYPES = [
  'canvas-text',
  'canvas-file',
  'canvas-link',
  'canvas-group',
  'canvas-unknown',
] as const
export type CanvasFlowType = (typeof CANVAS_FLOW_TYPES)[number]

export type CanvasNodeData = {
  /** The object read from the file (or its edited shallow copy). */
  canvas: CanvasNode
  /** Position in the file's `nodes` array; -1 for nodes added on screen. */
  canvasIndex: number
}
export type FlowNode = Node<CanvasNodeData, CanvasFlowType>

export type CanvasEdgeData = {
  canvas: CanvasEdge
  /** Drawn side of an end the file leaves without a (valid) side; never written. */
  autoFromSide?: Side
  autoToSide?: Side
}
export type FlowEdge = Edge<CanvasEdgeData>

export type Rect = { x: number; y: number; width: number; height: number }

export const SIDES: readonly Side[] = ['top', 'right', 'bottom', 'left']
const KNOWN_TYPES: ReadonlySet<string> = new Set(['text', 'file', 'link', 'group'])
/** Drawing size for a node whose file values are missing or not numbers (the file value is kept). */
const FALLBACK_WIDTH = 250
const FALLBACK_HEIGHT = 60
const ID_BYTES = 8
const PRESET_COLOR = /^[1-6]$/
const HEX_COLOR = /^#[0-9a-fA-F]{6}$/
/** Prefix of flow ids made up for elements whose file id is missing, empty or repeated. */
const SYNTHETIC_ID = '\u0000canvas-'

export function isSide(value: unknown): value is Side {
  return typeof value === 'string' && (SIDES as readonly string[]).includes(value)
}

/** Presets "1"–"6" become the theme variables of 06 2.5; `#RRGGBB` passes through; anything else is not drawn. */
export function cssColor(color: unknown): string | undefined {
  if (typeof color !== 'string') return undefined
  if (PRESET_COLOR.test(color)) return `var(--canvas-color-${color})`
  return HEX_COLOR.test(color) ? color : undefined
}

/** 16 lowercase hex characters from 8 random bytes, the id shape Obsidian writes. */
export function newCanvasId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(ID_BYTES))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

function finite(value: unknown, fallback: number): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))) return Number(value)
  return fallback
}

/** The rectangle canvasToFlow() draws for a file node. */
export function nodeGeometry(node: CanvasNode): Rect {
  return {
    x: finite(node.x, 0),
    y: finite(node.y, 0),
    width: finite(node.width, FALLBACK_WIDTH),
    height: finite(node.height, FALLBACK_HEIGHT),
  }
}

/** The rectangle of a flow node as it is now (after drags and resizes). */
export function flowRect(node: FlowNode): Rect {
  const drawn = nodeGeometry(node.data.canvas)
  return {
    x: node.position.x,
    y: node.position.y,
    width: node.width ?? drawn.width,
    height: node.height ?? drawn.height,
  }
}

/** Side pair used only for drawing an edge whose file entry has no sides. Never written back. */
export function autoSides(from: Rect, to: Rect): [Side, Side] {
  const dx = to.x + to.width / 2 - (from.x + from.width / 2)
  const dy = to.y + to.height / 2 - (from.y + from.height / 2)
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

/** Flow type of a file node type. */
export function flowTypeOf(type: unknown): CanvasFlowType {
  return typeof type === 'string' && KNOWN_TYPES.has(type) ? (`canvas-${type}` as CanvasFlowType) : 'canvas-unknown'
}

/** The file's endpoint id as the flow edge uses it. */
function endpoint(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function uniqueIds(values: readonly unknown[], prefix: string): string[] {
  const seen = new Set<string>()
  return values.map((value, index) => {
    const id = typeof value === 'string' || typeof value === 'number' ? String(value) : ''
    if (id === '' || seen.has(id)) return `${SYNTHETIC_ID}${prefix}-${index}`
    seen.add(id)
    return id
  })
}

function marker(stroke: string | undefined): EdgeMarker {
  return stroke === undefined ? { type: MarkerType.ArrowClosed } : { type: MarkerType.ArrowClosed, color: stroke }
}

/**
 * One file edge as a flow edge. `rects` gives the current rectangle of each flow node id so
 * that ends without a side get a drawn side (06 8.3).
 */
export function edgeToFlow(edge: CanvasEdge, rects: ReadonlyMap<string, Rect>, flowId: string = edge.id): FlowEdge {
  const source = endpoint(edge.fromNode)
  const target = endpoint(edge.toNode)
  const from = rects.get(source)
  const to = rects.get(target)
  const auto = from !== undefined && to !== undefined ? autoSides(from, to) : undefined
  const autoFromSide = isSide(edge.fromSide) ? undefined : auto?.[0]
  const autoToSide = isSide(edge.toSide) ? undefined : auto?.[1]
  const stroke = cssColor(edge.color)
  const flow: FlowEdge = {
    id: flowId,
    source,
    target,
    sourceHandle: isSide(edge.fromSide) ? edge.fromSide : (autoFromSide ?? null),
    targetHandle: isSide(edge.toSide) ? edge.toSide : (autoToSide ?? null),
    data: { canvas: edge, autoFromSide, autoToSide },
  }
  // Spec defaults: fromEnd "none", toEnd "arrow". They are drawn, never written.
  if (edge.fromEnd === 'arrow') flow.markerStart = marker(stroke)
  if (edge.toEnd !== 'none') flow.markerEnd = marker(stroke)
  if (typeof edge.label === 'string' && edge.label !== '') flow.label = edge.label
  if (stroke !== undefined) flow.style = { stroke }
  return flow
}

/** One file node as a flow node. */
export function nodeToFlow(node: CanvasNode, canvasIndex: number, flowId: string = node.id): FlowNode {
  const { x, y, width, height } = nodeGeometry(node)
  return {
    id: flowId,
    type: flowTypeOf(node.type),
    position: { x, y },
    width,
    height,
    data: { canvas: node, canvasIndex },
  }
}

function arrayOf<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

/**
 * The flow elements of a document. Groups are flat nodes (no parentId): array order is the
 * z-order, positions stay absolute (06 8.3). Use as `flowToCanvas(doc, ...canvasToFlow(doc))`.
 */
export function canvasToFlow(doc: CanvasDocument): [FlowNode[], FlowEdge[]] {
  const fileNodes = arrayOf<CanvasNode>(doc.nodes)
  const nodeIds = uniqueIds(
    fileNodes.map((node) => node.id),
    'node',
  )
  const nodes = fileNodes.map((node, index) => nodeToFlow(node, index, nodeIds[index]))
  const rects = new Map(nodes.map((node) => [node.id, flowRect(node)]))
  const fileEdges = arrayOf<CanvasEdge>(doc.edges)
  const edgeIds = uniqueIds(
    fileEdges.map((edge) => edge.id),
    'edge',
  )
  const edges = fileEdges.map((edge, index) => edgeToFlow(edge, rects, edgeIds[index]))
  return [nodes, edges]
}

/** Recomputes the drawn sides of side-less ends after nodes moved; unchanged edges stay the same objects. */
export function refreshAutoSides(nodes: readonly FlowNode[], edges: readonly FlowEdge[]): FlowEdge[] {
  const rects = new Map(nodes.map((node) => [node.id, flowRect(node)]))
  return edges.map((edge) => {
    const data = edge.data
    if (data === undefined || (data.autoFromSide === undefined && data.autoToSide === undefined)) return edge
    const from = rects.get(edge.source)
    const to = rects.get(edge.target)
    if (from === undefined || to === undefined) return edge
    const [fromSide, toSide] = autoSides(from, to)
    const nextFrom = data.autoFromSide === undefined ? undefined : fromSide
    const nextTo = data.autoToSide === undefined ? undefined : toSide
    if (nextFrom === data.autoFromSide && nextTo === data.autoToSide) return edge
    return {
      ...edge,
      sourceHandle: nextFrom ?? edge.sourceHandle,
      targetHandle: nextTo ?? edge.targetHandle,
      data: { ...data, autoFromSide: nextFrom, autoToSide: nextTo },
    }
  })
}

/** Ids of the nodes whose rectangle lies fully inside the group right now (computed at drag start). */
export function containedIds(group: FlowNode, nodes: readonly FlowNode[]): string[] {
  const g = flowRect(group)
  return nodes
    .filter((node) => node.id !== group.id)
    .filter((node) => {
      const r = flowRect(node)
      return g.x <= r.x && g.y <= r.y && g.x + g.width >= r.x + r.width && g.y + g.height >= r.y + r.height
    })
    .map((node) => node.id)
}

/** Moves the given nodes by the same delta; other nodes stay the same objects. */
export function moveNodes(nodes: readonly FlowNode[], ids: Iterable<string>, dx: number, dy: number): FlowNode[] {
  const moving = new Set(ids)
  return nodes.map((node) =>
    moving.has(node.id) ? { ...node, position: { x: node.position.x + dx, y: node.position.y + dy } } : node,
  )
}

/** Moves a group and the given members by the same delta. */
export function moveGroup(
  nodes: readonly FlowNode[],
  groupId: string,
  dx: number,
  dy: number,
  memberIds: readonly string[],
): FlowNode[] {
  return moveNodes(nodes, [groupId, ...memberIds], dx, dy)
}

/**
 * Sets or removes one user-owned key (`text`, `label`, `color`) of a file element. Returns the
 * same object when nothing changes; `undefined` removes the key, other keys keep their order.
 */
export function withKey<T extends Record<string, unknown>>(element: T, key: string, value: string | undefined): T {
  if (value === undefined) {
    if (!(key in element)) return element
    const copy: Record<string, unknown> = { ...element }
    delete copy[key]
    return copy as T
  }
  return element[key] === value ? element : { ...element, [key]: value }
}

/** Gives a flow edge a new file object and redraws its label, colour and markers; endpoints stay. */
export function restyleEdge(edge: FlowEdge, canvas: CanvasEdge): FlowEdge {
  const drawn = edgeToFlow(canvas, new Map(), edge.id)
  const next: FlowEdge = { ...edge, data: { ...edge.data, canvas } }
  for (const key of ['label', 'style', 'markerStart', 'markerEnd'] as const) {
    if (drawn[key] === undefined) delete next[key]
    else next[key] = drawn[key] as never
  }
  return next
}

/** Returns `base` itself when no change differs from it; otherwise `{...base, ...changes}` (new keys go last). */
function patch<T extends Record<string, unknown>>(base: T, changes: Record<string, unknown>): T {
  const changed = Object.keys(changes).some((key) => base[key] !== changes[key])
  return changed ? { ...base, ...changes } : base
}

function nodeToCanvas(node: FlowNode): CanvasNode {
  const base = node.data.canvas
  const drawn = nodeGeometry(base)
  const now = flowRect(node)
  const changes: Record<string, number> = {}
  for (const key of ['x', 'y', 'width', 'height'] as const) {
    // Integers only (05 5.2): round what the user moved or resized; leave the rest as read.
    if (now[key] !== drawn[key]) changes[key] = Math.round(now[key])
  }
  return patch(base, changes)
}

function edgeToCanvas(edge: FlowEdge, canvasIdOf: ReadonlyMap<string, string>): CanvasEdge {
  const data = edge.data
  if (data === undefined) {
    // An edge made outside edgeToFlow(); write what it shows.
    return {
      id: edge.id,
      fromNode: canvasIdOf.get(edge.source) ?? edge.source,
      toNode: canvasIdOf.get(edge.target) ?? edge.target,
      ...(isSide(edge.sourceHandle) ? { fromSide: edge.sourceHandle } : {}),
      ...(isSide(edge.targetHandle) ? { toSide: edge.targetHandle } : {}),
    }
  }
  const base = data.canvas
  const changes: Record<string, unknown> = {}
  if (edge.source !== endpoint(base.fromNode)) changes.fromNode = canvasIdOf.get(edge.source) ?? edge.source
  if (edge.target !== endpoint(base.toNode)) changes.toNode = canvasIdOf.get(edge.target) ?? edge.target
  const from = edge.sourceHandle ?? undefined
  const to = edge.targetHandle ?? undefined
  if (isSide(from) && from !== (data.autoFromSide ?? base.fromSide)) changes.fromSide = from
  if (isSide(to) && to !== (data.autoToSide ?? base.toSide)) changes.toSide = to
  return patch(base, changes)
}

/**
 * The document to save: `original` with the flow's nodes and edges (06 8.4). Flow array order is
 * the saved order. Top-level keys keep their order; `nodes` and `edges` are only added when the
 * document had them or now has elements.
 */
export function flowToCanvas(
  original: CanvasDocument,
  nodes: readonly FlowNode[],
  edges: readonly FlowEdge[],
): CanvasDocument {
  const canvasIdOf = new Map(nodes.map((node) => [node.id, String(node.data.canvas.id)]))
  const outNodes = nodes.map(nodeToCanvas)
  const outEdges = edges.map((edge) => edgeToCanvas(edge, canvasIdOf))
  const out: CanvasDocument = { ...original }
  if (Array.isArray(original.nodes) || outNodes.length > 0) out.nodes = outNodes
  if (Array.isArray(original.edges) || outEdges.length > 0) out.edges = outEdges
  return out
}

/** True when `out` (from flowToCanvas) holds the same elements, as the same objects, as `original`. */
export function sameElements(original: CanvasDocument, out: CanvasDocument): boolean {
  const same = (a: unknown, b: unknown): boolean => {
    const left = arrayOf<unknown>(a)
    const right = arrayOf<unknown>(b)
    return left.length === right.length && left.every((item, i) => item === right[i])
  }
  return same(original.nodes, out.nodes) && same(original.edges, out.edges)
}
