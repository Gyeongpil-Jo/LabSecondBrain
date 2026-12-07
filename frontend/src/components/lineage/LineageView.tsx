// Graph, detail and export of the Lineage screen for one filter (06 8.1, 8.2). The page mounts it
// with `key = filterKey(filter)`, so dragged positions and the selection last until the filter changes.

import { useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { lazy, Suspense, useMemo, useState } from 'react'
import { keys } from '@/api/keys'
import { traceLineage } from '@/api/lineage'
import type { LineageFilter, LineageGraph } from '@/api/types'
import { EmptyState } from '@/components/common/EmptyState'
import { buttonClass, toneClass } from '@/components/common/styles'
import { ExportCanvasDialog } from '@/components/lineage/ExportCanvasDialog'
import { exportPositions } from '@/components/lineage/filter'
import { LineageDetail } from '@/components/lineage/LineageDetail'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT } from '@/i18n'
import { layoutLineage, lineageFromSets, lineageOf, usesSimpleLayout, type XY } from '@/lib/lineageLayout'

/** React Flow stays out of the page chunk (06 2.1). */
const LineageCanvas = lazy(() =>
  import('@/components/lineage/LineageCanvas').then((module) => ({ default: module.LineageCanvas })),
)

export type LineageViewProps = {
  graph: LineageGraph
  /** Changes when a new graph arrives for the same filter (dataUpdatedAt); remounts the canvas. */
  version: number
  filter: LineageFilter
  /** A newer graph is loading; the shown one is the previous result. */
  updating: boolean
  onFocusRoot: (path: string) => void
}

export function LineageView({ graph, version, filter, updating, onFocusRoot }: LineageViewProps) {
  const t = useT()
  const gates = useFeatureGates()
  const [moved, setMoved] = useState<Record<string, XY>>({})
  const [selected, setSelected] = useState<string | null>(null)
  const [exportOpen, setExportOpen] = useState(false)

  const layout = useMemo(
    () =>
      layoutLineage(
        graph.nodes.map((node) => ({ id: node.path, column: node.column, name: node.name })),
        graph.edges,
      ),
    [graph.nodes, graph.edges],
  )
  const positions = useMemo(() => ({ ...layout, ...moved }), [layout, moved])

  const selectedNode = graph.nodes.find((node) => node.path === selected) ?? null
  const trace = useQuery({
    queryKey: keys.lineageTrace({ path: selected ?? '' }),
    queryFn: ({ signal }) => traceLineage({ path: selected ?? '' }, signal),
    enabled: selectedNode !== null,
  })
  // Highlight at once from the drawn edges, then from the server's trace, which also knows the
  // relations through nodes the filter hides (06 8.1).
  const highlight = useMemo(() => {
    if (selectedNode === null) return null
    const traced = trace.data
    if (traced !== undefined && traced.root === selectedNode.path) {
      return lineageFromSets(selectedNode.path, traced.ancestors, traced.descendants)
    }
    return lineageOf(selectedNode.path, graph.edges)
  }, [selectedNode, trace.data, graph.edges])

  const exportReason = gates.write ?? (graph.truncated ? t('lineage.exportTruncated') : null)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-1.5">
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={exportReason !== null || graph.nodes.length === 0}
          title={exportReason ?? undefined}
          onClick={() => setExportOpen(true)}
        >
          <Download size={14} aria-hidden="true" />
          {t('lineage.exportButton')}
        </button>
        {updating && (
          <span role="status" className="text-xs text-muted">
            {t('lineage.updating')}
          </span>
        )}
        {usesSimpleLayout(graph.nodes.length) && (
          <span role="status" className="text-xs text-muted">
            {t('lineage.simpleLayout')}
          </span>
        )}
      </div>
      {graph.truncated && (
        <p role="status" className={`border-b px-4 py-2 text-sm ${toneClass.warning}`}>
          {t('lineage.truncated')}
        </p>
      )}
      <div className="flex min-h-0 flex-1">
        <div className="relative min-h-0 min-w-0 flex-1">
          {graph.nodes.length === 0 ? (
            <EmptyState title={t('lineage.graphEmpty')} description={t('lineage.graphEmptyHint')} />
          ) : (
            <Suspense fallback={<div className="h-full w-full animate-pulse bg-surface-alt" />}>
              <LineageCanvas
                key={version}
                graph={graph}
                positions={positions}
                selected={selected}
                highlight={highlight}
                onSelect={setSelected}
                onNodeMoved={(path, position) => setMoved((current) => ({ ...current, [path]: position }))}
              />
            </Suspense>
          )}
        </div>
        <LineageDetail graph={graph} node={selectedNode} onFocusRoot={onFocusRoot} />
      </div>
      <ExportCanvasDialog
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        filter={filter}
        positions={() =>
          exportPositions(
            positions,
            graph.nodes.map((node) => node.path),
          )
        }
      />
    </div>
  )
}
