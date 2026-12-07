// The read-only lineage graph (06 8.1). Edges come from the server only (D-22).

import {
  applyNodeChanges,
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type Edge,
  type NodeChange,
  type NodeTypes,
} from '@xyflow/react'
import { useCallback, useMemo, useState } from 'react'
import type { LineageGraph } from '@/api/types'
import { EntityNodeView, type EntityNode } from '@/components/lineage/EntityNode'
import { useColorMode } from '@/components/lineage/useColorMode'
import { localize, useLanguage, useT } from '@/i18n'
import { LINEAGE_NODE_HEIGHT, LINEAGE_NODE_WIDTH, type Lineage, type XY } from '@/lib/lineageLayout'

/** Module scope: a new nodeTypes object per render remounts every node. */
const nodeTypes = { entity: EntityNodeView } satisfies NodeTypes

const MIN_ZOOM = 0.05
const ON_PATH_CLASS = 'lineage-edge-on-path'
const OFF_PATH_CLASS = 'lineage-edge-off-path'

export type LineageCanvasProps = {
  graph: LineageGraph
  /** Top-left position of every node (layoutLineage plus the user's drags). */
  positions: Readonly<Record<string, XY>>
  selected: string | null
  highlight: Lineage | null
  /** A node or the empty pane was clicked; never called when readOnly. */
  onSelect?: (path: string | null) => void
  /** A drag ended; positions stay in memory until the filter changes. Never called when readOnly. */
  onNodeMoved?: (path: string, position: XY) => void
  /**
   * A view only (the Tables lineage preset, 06 9.3): nodes cannot be dragged, connected or selected,
   * and clicks change nothing. Panning and zooming still work. The given selection and highlight are drawn.
   */
  readOnly?: boolean
}

/** Changes a read-only canvas still applies: React Flow's own measurements, never moves or selections. */
function isMeasurement(change: NodeChange<EntityNode>): boolean {
  return change.type === 'dimensions'
}

export function edgeId(edge: { source: string; target: string; field: string }): string {
  return `${edge.source}\n${edge.field}\n${edge.target}`
}

/** Flow edges of the graph; with a highlight, path edges get the accent class and the rest fade (canvas.css). */
export function lineageEdges(graph: Pick<LineageGraph, 'nodes' | 'edges'>, highlight: Lineage | null): Edge[] {
  const ids = new Set(graph.nodes.map((node) => node.path))
  return graph.edges
    .filter((edge) => ids.has(edge.source) && ids.has(edge.target))
    .map((edge) => {
      const onPath = highlight?.hasEdge(edge) ?? false
      return {
        id: edgeId(edge),
        source: edge.source,
        target: edge.target,
        deletable: false,
        className: highlight === null ? undefined : onPath ? ON_PATH_CLASS : OFF_PATH_CLASS,
        animated: onPath,
      }
    })
}

export function LineageCanvas({
  graph,
  positions,
  selected,
  highlight,
  onSelect,
  onNodeMoved,
  readOnly = false,
}: LineageCanvasProps) {
  const t = useT()
  const language = useLanguage()
  const colorMode = useColorMode()
  const typeLabelOf = useMemo(() => {
    const labels = new Map(graph.columns.map((column) => [column.type, localize(column.label, language)]))
    return new Map(graph.nodes.map((node) => [node.path, labels.get(node.type) ?? node.type]))
  }, [graph.columns, graph.nodes, language])

  // Positions and React Flow's measurements live in this state; highlighting is derived per render.
  const [nodes, setNodes] = useState<EntityNode[]>(() =>
    graph.nodes.map((node) => ({
      id: node.path,
      type: 'entity',
      position: positions[node.path] ?? { x: 0, y: 0 },
      width: LINEAGE_NODE_WIDTH,
      height: LINEAGE_NODE_HEIGHT,
      connectable: false,
      deletable: false,
      data: {
        name: node.name,
        title: node.title,
        typeLabel: node.type,
        status: node.status,
        color: node.color,
        focused: false,
        dimmed: false,
      },
    })),
  )
  const onNodesChange = useCallback(
    (changes: NodeChange<EntityNode>[]) => {
      const applied = readOnly ? changes.filter(isMeasurement) : changes
      if (applied.length > 0) setNodes((current) => applyNodeChanges(applied, current))
    },
    [readOnly],
  )

  const shownNodes = useMemo<EntityNode[]>(
    () =>
      nodes.map((node) => ({
        ...node,
        data: {
          ...node.data,
          typeLabel: typeLabelOf.get(node.id) ?? node.data.typeLabel,
          focused: node.id === selected,
          dimmed: highlight !== null && !highlight.nodes.has(node.id),
        },
      })),
    [nodes, typeLabelOf, selected, highlight],
  )

  const shownEdges = useMemo(() => lineageEdges(graph, highlight), [graph, highlight])

  return (
    <div className="lineage-graph h-full w-full" data-testid="lineage-canvas" aria-label={t('lineage.graphLabel')}>
      <ReactFlow
        nodes={shownNodes}
        edges={shownEdges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeClick={readOnly ? undefined : (_event, node) => onSelect?.(node.id)}
        onNodeDragStop={readOnly ? undefined : (_event, node) => onNodeMoved?.(node.id, node.position)}
        onPaneClick={readOnly ? undefined : () => onSelect?.(null)}
        nodesDraggable={!readOnly}
        elementsSelectable={!readOnly}
        nodesConnectable={false}
        edgesReconnectable={false}
        deleteKeyCode={null}
        nodeOrigin={[0, 0]}
        colorMode={colorMode}
        minZoom={MIN_ZOOM}
        fitView
      >
        <Background />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable />
      </ReactFlow>
    </div>
  )
}
