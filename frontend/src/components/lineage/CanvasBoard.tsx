// The JSON Canvas board (06 8.3, 8.4): lossless editing of a vault `.canvas` and explicit save.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  applyEdgeChanges,
  applyNodeChanges,
  Background,
  ConnectionMode,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Connection,
  type EdgeChange,
  type NodeChange,
  type OnNodeDrag,
  type Viewport,
  type XYPosition,
} from '@xyflow/react'
import { FileText, Group, Link2, Save, Trash2, Type } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createCanvas, getCanvas, saveCanvas } from '@/api/canvas'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import type { CanvasDoc, CanvasFileInfo, CanvasSaveResult, CanvasViolation, JsonObject, NameHit } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteCombobox } from '@/components/common/NoteCombobox'
import { PathText } from '@/components/common/PathText'
import { buttonClass, iconButtonClass, inputClass, toneClass } from '@/components/common/styles'
import {
  conflictCounts,
  conflictCurrent,
  violationsOf,
  type CanvasConflictCurrent,
} from '@/components/lineage/canvasConflict'
import { CanvasBoardContext, canvasNodeTypes, type CanvasBoardContextValue } from '@/components/lineage/canvasNodes'
import { useColorMode } from '@/components/lineage/useColorMode'
import { usePaletteSave } from '@/components/shell/CommandPalette'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { errorMessage, useLanguage, useT, type Translate } from '@/i18n'
import {
  canvasToFlow,
  containedIds,
  edgeToFlow,
  flowRect,
  flowToCanvas,
  isSide,
  moveNodes,
  newCanvasId,
  nodeToFlow,
  refreshAutoSides,
  restyleEdge,
  sameElements,
  withKey,
  type CanvasDocument,
  type CanvasEdge,
  type CanvasNode,
  type FlowEdge,
  type FlowNode,
} from '@/lib/canvasFlow'
import { pushNotice } from '@/lib/store'

/** Swatches for the six JSON Canvas presets (06 2.5); full class names so Tailwind sees them. */
const PRESET_SWATCHES = [
  ['1', 'bg-canvas-1'],
  ['2', 'bg-canvas-2'],
  ['3', 'bg-canvas-3'],
  ['4', 'bg-canvas-4'],
  ['5', 'bg-canvas-5'],
  ['6', 'bg-canvas-6'],
] as const
const MIN_ZOOM = 0.05
const SAFE_URL = /^https?:\/\/\S+$/i
const IMAGE_EXTENSIONS: ReadonlySet<string> = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'avif'])
/** Default sizes of cards added on screen (Obsidian's defaults). */
const NEW_SIZE = {
  text: { width: 250, height: 60 },
  file: { width: 400, height: 400 },
  link: { width: 400, height: 400 },
  group: { width: 400, height: 300 },
} as const

/** Pan and zoom are not in the file (06 8.4): kept per path for the page's lifetime. */
const viewports = new Map<string, Viewport>()

export type CanvasBoardProps = { path: string }

/** Loads `path` and shows the board; 422 canvas_unreadable shows only the error and the path. */
export function CanvasBoard({ path }: CanvasBoardProps) {
  const query = useQuery({ queryKey: keys.canvasFile(path), queryFn: ({ signal }) => getCanvas(path, signal) })
  if (query.isPending) {
    return <div className="h-full w-full animate-pulse bg-surface-alt" data-testid="canvas-loading" />
  }
  if (query.isError) {
    return (
      <div className="flex flex-col gap-2 p-6">
        <ErrorPanel error={query.error} onRetry={() => void query.refetch()} />
        <PathText value={path} />
      </div>
    )
  }
  return (
    <ReactFlowProvider>
      <CanvasEditor key={path} path={path} disk={query.data} />
    </ReactFlowProvider>
  )
}

type Base = { doc: CanvasDocument; sha256: string }

function fileKind(hit: NameHit): CanvasFileInfo['kind'] {
  const ext = hit.ext.replace(/^\./, '').toLowerCase()
  if (ext === 'md') return 'note'
  if (ext === 'canvas') return 'canvas'
  return IMAGE_EXTENSIONS.has(ext) ? 'image' : 'other'
}

export function violationText(t: Translate, violation: CanvasViolation): string {
  switch (violation.code) {
    case 'schema':
      return t('lineage.violationSchema', { key: violation.key ?? '' })
    case 'duplicate_id':
      return t('lineage.violationDuplicateId')
    case 'dangling_edge':
      return t('lineage.violationDanglingEdge')
    case 'non_positive_size':
      return t('lineage.violationNonPositiveSize')
    case 'bad_file_path':
      return t('lineage.violationBadFilePath')
    default:
      return t('lineage.violationOther', { code: violation.code })
  }
}

function scopeText(t: Translate, violation: CanvasViolation): string {
  const id = violation.element_id ?? ''
  if (violation.scope === 'node') return t('lineage.scopeNode', { id })
  if (violation.scope === 'edge') return t('lineage.scopeEdge', { id })
  return t('lineage.scopeDocument')
}

function ViolationList({
  violations,
  onPick,
  label,
}: {
  violations: readonly CanvasViolation[]
  onPick: (violation: CanvasViolation) => void
  label: string
}) {
  const t = useT()
  return (
    <ul aria-label={label} className="flex max-h-40 flex-col gap-1 overflow-auto">
      {violations.map((violation, index) => (
        <li key={`${violation.code}-${violation.element_id ?? ''}-${violation.key ?? ''}-${index}`}>
          <button type="button" className="text-left text-sm text-fg hover:underline" onClick={() => onPick(violation)}>
            <span className="font-medium">{scopeText(t, violation)}</span>: {violationText(t, violation)}
          </button>
        </li>
      ))}
    </ul>
  )
}

function CanvasEditor({ path, disk }: { path: string; disk: CanvasDoc }) {
  const t = useT()
  const language = useLanguage()
  const colorMode = useColorMode()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const readOnly = gates.write !== null
  const flow = useReactFlow<FlowNode, FlowEdge>()
  const wrapper = useRef<HTMLDivElement>(null)

  // The first render reads the disk document; later loads go through load().
  const [initial] = useState(() => {
    const doc = disk.document as CanvasDocument
    const [nodes, edges] = canvasToFlow(doc)
    return { base: { doc, sha256: disk.sha256 }, nodes, edges }
  })
  const [base, setBase] = useState<Base>(initial.base)
  const [nodes, setNodes] = useState<FlowNode[]>(initial.nodes)
  const [edges, setEdges] = useState<FlowEdge[]>(initial.edges)
  const [addedFiles, setAddedFiles] = useState<Record<string, CanvasFileInfo>>({})
  const [violations, setViolations] = useState<CanvasViolation[]>([])
  const [conflict, setConflict] = useState<{ current: CanvasConflictCurrent } | null>(null)
  const [dialog, setDialog] = useState<'file' | 'link' | null>(null)
  const groupDrag = useRef<{ id: string; members: string[]; last: XYPosition } | null>(null)

  const load = (doc: CanvasDocument, sha256: string): void => {
    const [nextNodes, nextEdges] = canvasToFlow(doc)
    setBase({ doc, sha256 })
    setNodes(nextNodes)
    setEdges(nextEdges)
    setViolations([])
  }

  const out = useMemo(() => flowToCanvas(base.doc, nodes, edges), [base.doc, nodes, edges])
  const dirty = !sameElements(base.doc, out)
  const shownEdges = useMemo(() => refreshAutoSides(nodes, edges), [nodes, edges])
  const externalChange = disk.sha256 !== base.sha256
  if (externalChange && !dirty) {
    // A clean board follows the disk (vault.changed refetched the file).
    load(disk.document as CanvasDocument, disk.sha256)
  }

  const storeSaved = (document: CanvasDocument, result: CanvasSaveResult): void => {
    load(document, result.sha256)
    setConflict(null)
    client.setQueryData<CanvasDoc>(keys.canvasFile(path), (previous) =>
      previous === undefined
        ? previous
        : {
            ...previous,
            sha256: result.sha256,
            mtime: result.mtime ?? previous.mtime,
            document: document as JsonObject,
            warnings: result.warnings,
          },
    )
    void client.invalidateQueries({ queryKey: keys.links(path) })
    void client.invalidateQueries({ queryKey: keys.canvasList() })
    pushNotice('success', t('lineage.saved'))
  }

  const onSaveError = (error: unknown): void => {
    if (isApiError(error) && error.code === 'write_conflict') {
      setConflict({ current: conflictCurrent(error.details) })
    } else if (isApiError(error) && error.code === 'canvas_invalid') {
      setViolations(violationsOf(error.details))
    } else {
      pushNotice('critical', errorMessage(language, error))
    }
  }

  const save = useMutation({
    mutationFn: ({ document, ifMatch }: { document: CanvasDocument; ifMatch: string }) =>
      saveCanvas(path, document as JsonObject, ifMatch),
    onSuccess: (result, { document }) => storeSaved(document, result),
    onError: onSaveError,
  })
  const recreate = useMutation({
    mutationFn: (document: CanvasDocument) => createCanvas({ path, document: document as JsonObject }),
    onSuccess: (result, document) => storeSaved(document, result),
    onError: onSaveError,
  })

  const loadDisk = (doc: CanvasDocument, sha256: string): void => {
    load(doc, sha256)
    setConflict(null)
    client.setQueryData<CanvasDoc>(keys.canvasFile(path), (previous) =>
      previous === undefined ? previous : { ...previous, sha256, document: doc as JsonObject },
    )
    void client.invalidateQueries({ queryKey: keys.canvasFile(path) })
  }

  const selectElement = (id: string | null): void => {
    setNodes((current) =>
      current.map((node) => {
        const selected = id !== null && node.data.canvas.id === id
        return node.selected === selected ? node : { ...node, selected }
      }),
    )
    setEdges((current) =>
      current.map((edge) => {
        const selected = id !== null && edge.data?.canvas.id === id
        return edge.selected === selected ? edge : { ...edge, selected }
      }),
    )
  }

  const context = useMemo<CanvasBoardContextValue>(
    () => ({
      files: { ...disk.files, ...addedFiles },
      readOnly,
      onTextChange: (nodeId, text) =>
        setNodes((current) =>
          current.map((node) => {
            if (node.id !== nodeId) return node
            const canvas = withKey(node.data.canvas, 'text', text)
            return canvas === node.data.canvas ? node : { ...node, data: { ...node.data, canvas } }
          }),
        ),
    }),
    [disk.files, addedFiles, readOnly],
  )

  const selectedNodes = nodes.filter((node) => node.selected)
  const selectedEdges = edges.filter((edge) => edge.selected)
  const singleEdge = selectedNodes.length === 0 && selectedEdges.length === 1 ? selectedEdges[0] : undefined

  const setColor = (color: string | undefined): void => {
    setNodes((current) =>
      current.map((node) => {
        if (!node.selected) return node
        const canvas = withKey(node.data.canvas, 'color', color)
        return canvas === node.data.canvas ? node : { ...node, data: { ...node.data, canvas } }
      }),
    )
    setEdges((current) =>
      current.map((edge) => {
        if (!edge.selected || edge.data === undefined) return edge
        const canvas = withKey(edge.data.canvas, 'color', color)
        return canvas === edge.data.canvas ? edge : restyleEdge(edge, canvas)
      }),
    )
  }

  const setEdgeLabel = (edgeId: string, label: string): void => {
    setEdges((current) =>
      current.map((edge) => {
        if (edge.id !== edgeId || edge.data === undefined) return edge
        const canvas = withKey(edge.data.canvas, 'label', label === '' ? undefined : label)
        return canvas === edge.data.canvas ? edge : restyleEdge(edge, canvas)
      }),
    )
  }

  const deleteSelected = (): void => {
    const removed = new Set(selectedNodes.map((node) => node.id))
    setNodes((current) => current.filter((node) => !removed.has(node.id)))
    // Edges of a removed card go too; keeping them would be a dangling_edge violation.
    setEdges((current) =>
      current.filter((edge) => !edge.selected && !removed.has(edge.source) && !removed.has(edge.target)),
    )
  }

  const viewCentre = (): XYPosition => {
    const rect = wrapper.current?.getBoundingClientRect()
    if (rect === undefined) return { x: 0, y: 0 }
    return flow.screenToFlowPosition({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 })
  }

  const addNode = (fields: Record<string, unknown>, size: { width: number; height: number }): void => {
    const centre = viewCentre()
    const id = newCanvasId()
    const isGroup = fields.type === 'group'
    const canvas = {
      id,
      ...fields,
      x: Math.round(centre.x - size.width / 2),
      y: Math.round(centre.y - size.height / 2),
      ...size,
    } as CanvasNode
    const node = { ...nodeToFlow(canvas, -1), selected: true }
    setNodes((current) => [
      // A new group goes to the back so it does not cover the cards (06 8.3).
      ...(isGroup ? [node] : []),
      ...current.map((other) => (other.selected ? { ...other, selected: false } : other)),
      ...(isGroup ? [] : [node]),
    ])
  }

  const addFile = (hit: NameHit): void => {
    setAddedFiles((current) => ({
      ...current,
      [hit.path]: { path: hit.path, kind: fileKind(hit), title: hit.title || null, type: hit.type },
    }))
    addNode({ type: 'file', file: hit.path }, NEW_SIZE.file)
    setDialog(null)
  }

  const onNodesChange = (changes: NodeChange<FlowNode>[]): void =>
    setNodes((current) => applyNodeChanges(changes, current))
  const onEdgesChange = (changes: EdgeChange<FlowEdge>[]): void =>
    setEdges((current) => applyEdgeChanges(changes, current))

  const canvasIdOf = (flowId: string): string => {
    const node = nodes.find((candidate) => candidate.id === flowId)
    return node === undefined ? flowId : String(node.data.canvas.id)
  }

  const onConnect = (connection: Connection): void => {
    const canvas: CanvasEdge = {
      id: newCanvasId(),
      fromNode: canvasIdOf(connection.source),
      ...(isSide(connection.sourceHandle) ? { fromSide: connection.sourceHandle } : {}),
      toNode: canvasIdOf(connection.target),
      ...(isSide(connection.targetHandle) ? { toSide: connection.targetHandle } : {}),
    }
    const rects = new Map(nodes.map((node) => [node.id, flowRect(node)]))
    setEdges((current) => [...current, edgeToFlow(canvas, rects)])
  }

  const onReconnect = (old: FlowEdge, connection: Connection): void => {
    setEdges((current) =>
      current.map((edge) => {
        if (edge.id !== old.id || edge.data === undefined) return edge
        const keepFrom = connection.source === edge.source && connection.sourceHandle === edge.sourceHandle
        const keepTo = connection.target === edge.target && connection.targetHandle === edge.targetHandle
        return {
          ...edge,
          source: connection.source,
          target: connection.target,
          sourceHandle: connection.sourceHandle,
          targetHandle: connection.targetHandle,
          data: {
            ...edge.data,
            autoFromSide: keepFrom ? edge.data.autoFromSide : undefined,
            autoToSide: keepTo ? edge.data.autoToSide : undefined,
          },
        }
      }),
    )
  }

  // Groups are flat nodes: dragging one carries the cards fully inside it (06 8.3).
  const onNodeDragStart: OnNodeDrag<FlowNode> = (_event, node, dragged) => {
    if (node.type !== 'canvas-group') {
      groupDrag.current = null
      return
    }
    const draggedIds = new Set(dragged.map((other) => other.id))
    const members = containedIds(node, nodes).filter((id) => !draggedIds.has(id))
    groupDrag.current = { id: node.id, members, last: node.position }
  }
  const onNodeDrag: OnNodeDrag<FlowNode> = (_event, node) => {
    const drag = groupDrag.current
    if (drag === null || drag.id !== node.id) return
    const dx = node.position.x - drag.last.x
    const dy = node.position.y - drag.last.y
    drag.last = node.position
    if (dx !== 0 || dy !== 0) setNodes((current) => moveNodes(current, drag.members, dx, dy))
  }

  const pickViolation = (violation: CanvasViolation): void => selectElement(violation.element_id)
  const saving = save.isPending || recreate.isPending

  // 06 2.7: the palette's "note.save" saves the open canvas like the toolbar button, with the
  // editor's rules: registered only while there are changes and the vault can be written.
  const latestSave = useRef<() => void>(() => {})
  useEffect(() => {
    latestSave.current = () => {
      if (!saving) save.mutate({ document: out, ifMatch: base.sha256 })
    }
  })
  const saveNow = useCallback(() => latestSave.current(), [])
  usePaletteSave(dirty && !readOnly ? saveNow : null)

  const savedViewport = viewports.get(path)
  const counts = conflict?.current ? conflictCounts(out, conflict.current.document) : null

  return (
    <CanvasBoardContext.Provider value={context}>
      <div className="flex h-full min-h-0 flex-col" aria-label={t('lineage.canvasLabel', { path })}>
        <div
          role="toolbar"
          aria-label={t('lineage.canvasToolbar')}
          className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-1.5"
        >
          <button
            type="button"
            className={buttonClass.primary}
            disabled={readOnly || saving}
            title={gates.write ?? undefined}
            onClick={() => save.mutate({ document: out, ifMatch: base.sha256 })}
          >
            <Save size={14} aria-hidden="true" />
            {saving ? t('lineage.saving') : t('lineage.save')}
          </button>
          {dirty && <span className="px-2 text-xs text-muted">{t('lineage.unsaved')}</span>}
          <span className="mx-1 h-5 w-px bg-border" aria-hidden="true" />
          <ToolButton
            label={t('lineage.addText')}
            disabledReason={gates.write}
            onClick={() => addNode({ type: 'text', text: '' }, NEW_SIZE.text)}
          >
            <Type size={16} aria-hidden="true" />
          </ToolButton>
          <ToolButton label={t('lineage.addFile')} disabledReason={gates.write} onClick={() => setDialog('file')}>
            <FileText size={16} aria-hidden="true" />
          </ToolButton>
          <ToolButton label={t('lineage.addLink')} disabledReason={gates.write} onClick={() => setDialog('link')}>
            <Link2 size={16} aria-hidden="true" />
          </ToolButton>
          <ToolButton
            label={t('lineage.addGroup')}
            disabledReason={gates.write}
            onClick={() => addNode({ type: 'group' }, NEW_SIZE.group)}
          >
            <Group size={16} aria-hidden="true" />
          </ToolButton>
          <span className="mx-1 h-5 w-px bg-border" aria-hidden="true" />
          {PRESET_SWATCHES.map(([color, swatch]) => (
            <button
              key={color}
              type="button"
              aria-label={t('lineage.colorPreset', { n: color })}
              title={t('lineage.colorPreset', { n: color })}
              className={`size-5 rounded-full border border-border ${swatch} disabled:opacity-40`}
              disabled={readOnly || (selectedNodes.length === 0 && selectedEdges.length === 0)}
              onClick={() => setColor(color)}
            />
          ))}
          <button
            type="button"
            className={`${buttonClass.ghost} text-xs`}
            disabled={readOnly || (selectedNodes.length === 0 && selectedEdges.length === 0)}
            onClick={() => setColor(undefined)}
          >
            {t('lineage.colorNone')}
          </button>
          {singleEdge !== undefined && (
            <input
              aria-label={t('lineage.edgeLabel')}
              placeholder={t('lineage.edgeLabel')}
              className={`${inputClass} w-40`}
              disabled={readOnly}
              value={typeof singleEdge.data?.canvas.label === 'string' ? singleEdge.data.canvas.label : ''}
              onChange={(event) => setEdgeLabel(singleEdge.id, event.target.value)}
            />
          )}
          <ToolButton
            label={t('lineage.deleteSelected')}
            disabledReason={gates.write}
            disabled={selectedNodes.length === 0 && selectedEdges.length === 0}
            onClick={deleteSelected}
          >
            <Trash2 size={16} aria-hidden="true" />
          </ToolButton>
        </div>

        {externalChange && dirty && (
          <div role="status" className={`flex items-center gap-3 border-b px-3 py-2 text-sm ${toneClass.warning}`}>
            <span>{t('lineage.externalChange')}</span>
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => loadDisk(disk.document as CanvasDocument, disk.sha256)}
            >
              {t('lineage.conflictLoadDisk')}
            </button>
          </div>
        )}
        {violations.length > 0 && (
          <div role="alert" className={`border-b px-3 py-2 ${toneClass.critical}`}>
            <p className="mb-1 text-sm font-medium">{t('lineage.violationsTitle', { count: violations.length })}</p>
            <ViolationList
              violations={violations}
              onPick={pickViolation}
              label={t('lineage.violationsTitle', { count: violations.length })}
            />
          </div>
        )}
        {disk.warnings.length > 0 && (
          <details className={`border-b px-3 py-2 text-sm ${toneClass.info}`}>
            <summary className="cursor-pointer">
              {t('lineage.warningsSummary', { count: disk.warnings.length })}
            </summary>
            <ViolationList
              violations={disk.warnings}
              onPick={pickViolation}
              label={t('lineage.warningsSummary', { count: disk.warnings.length })}
            />
          </details>
        )}

        <div ref={wrapper} className="canvas-board relative min-h-0 flex-1" data-testid="canvas-board">
          {nodes.length === 0 && (
            <p className="pointer-events-none absolute inset-x-0 top-6 z-10 text-center text-sm text-muted">
              {t('lineage.canvasEmpty')}
            </p>
          )}
          <ReactFlow<FlowNode, FlowEdge>
            nodes={nodes}
            edges={shownEdges}
            nodeTypes={canvasNodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={readOnly ? undefined : onConnect}
            onReconnect={readOnly ? undefined : onReconnect}
            onNodeDragStart={onNodeDragStart}
            onNodeDrag={onNodeDrag}
            onNodeDragStop={() => {
              groupDrag.current = null
            }}
            onMoveEnd={(_event, viewport) => viewports.set(path, viewport)}
            nodesDraggable={!readOnly}
            nodesConnectable={!readOnly}
            edgesReconnectable={!readOnly}
            deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
            nodeOrigin={[0, 0]}
            connectionMode={ConnectionMode.Loose}
            elevateNodesOnSelect={false}
            colorMode={colorMode}
            minZoom={MIN_ZOOM}
            fitView={savedViewport === undefined}
            defaultViewport={savedViewport}
          >
            <Background />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
        </div>
      </div>

      <AddFileDialog open={dialog === 'file'} onClose={() => setDialog(null)} onAdd={addFile} />
      <AddLinkDialog
        open={dialog === 'link'}
        onClose={() => setDialog(null)}
        onAdd={(url) => {
          addNode({ type: 'link', url }, NEW_SIZE.link)
          setDialog(null)
        }}
      />
      <Dialog
        open={conflict !== null}
        onClose={() => setConflict(null)}
        title={t('lineage.conflictTitle')}
        footer={
          conflict?.current ? (
            <>
              <button type="button" className={buttonClass.secondary} onClick={() => setConflict(null)}>
                {t('common.close')}
              </button>
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => {
                  const current = conflict.current
                  if (current !== null) loadDisk(current.document, current.sha256)
                }}
              >
                {t('lineage.conflictLoadDisk')}
              </button>
              <button
                type="button"
                className={buttonClass.danger}
                disabled={saving}
                onClick={() => {
                  const current = conflict.current
                  if (current !== null) save.mutate({ document: out, ifMatch: current.sha256 })
                }}
              >
                {t('lineage.conflictOverwrite')}
              </button>
            </>
          ) : (
            <>
              <button type="button" className={buttonClass.secondary} onClick={() => setConflict(null)}>
                {t('common.close')}
              </button>
              <button
                type="button"
                className={buttonClass.primary}
                disabled={saving}
                onClick={() => recreate.mutate(out)}
              >
                {t('lineage.conflictRecreate')}
              </button>
            </>
          )
        }
      >
        {counts === null ? (
          <p className="text-sm">{t('lineage.conflictDeleted')}</p>
        ) : (
          <div className="flex flex-col gap-1 text-sm">
            <p>{t('lineage.conflictDescription')}</p>
            <p data-testid="conflict-nodes">{t('lineage.conflictNodes', counts.nodes)}</p>
            <p data-testid="conflict-edges">{t('lineage.conflictEdges', counts.edges)}</p>
          </div>
        )}
      </Dialog>
    </CanvasBoardContext.Provider>
  )
}

function ToolButton({
  label,
  disabledReason,
  disabled = false,
  onClick,
  children,
}: {
  label: string
  disabledReason: string | null
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={disabledReason ?? label}
      className={iconButtonClass}
      disabled={disabledReason !== null || disabled}
      onClick={onClick}
    >
      {children}
    </button>
  )
}

function AddFileDialog({
  open,
  onClose,
  onAdd,
}: {
  open: boolean
  onClose: () => void
  onAdd: (hit: NameHit) => void
}) {
  const t = useT()
  const [value, setValue] = useState('')
  const [hit, setHit] = useState<NameHit | null>(null)
  const close = (): void => {
    setValue('')
    setHit(null)
    onClose()
  }
  return (
    <Dialog
      open={open}
      onClose={close}
      title={t('lineage.addFileTitle')}
      footer={
        <>
          <button type="button" className={buttonClass.secondary} onClick={close}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={hit === null}
            onClick={() => {
              if (hit === null) return
              onAdd(hit)
              setValue('')
              setHit(null)
            }}
          >
            {t('lineage.addConfirm')}
          </button>
        </>
      }
    >
      <NoteCombobox
        label={t('lineage.addFileField')}
        kind="any"
        showType
        value={value}
        onChange={(next) => {
          setValue(next)
          setHit(null)
        }}
        onSelect={setHit}
      />
    </Dialog>
  )
}

function AddLinkDialog({ open, onClose, onAdd }: { open: boolean; onClose: () => void; onAdd: (url: string) => void }) {
  const t = useT()
  const [url, setUrl] = useState('')
  const valid = SAFE_URL.test(url.trim())
  const close = (): void => {
    setUrl('')
    onClose()
  }
  return (
    <Dialog
      open={open}
      onClose={close}
      title={t('lineage.addLinkTitle')}
      footer={
        <>
          <button type="button" className={buttonClass.secondary} onClick={close}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={!valid}
            onClick={() => {
              onAdd(url.trim())
              setUrl('')
            }}
          >
            {t('lineage.addConfirm')}
          </button>
        </>
      }
    >
      <label className="flex flex-col gap-1 text-sm">
        {t('lineage.addLinkField')}
        <input
          type="url"
          className={inputClass}
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          placeholder="https://"
        />
      </label>
      {url.trim() !== '' && !valid && <p className="mt-1 text-xs text-critical">{t('lineage.addLinkInvalid')}</p>}
    </Dialog>
  )
}
