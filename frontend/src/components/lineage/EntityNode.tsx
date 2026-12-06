import { Handle, Position, type Node, type NodeProps } from '@xyflow/react'
import type { CanvasPresetColor } from '@/api/types'
import { StatusBadge } from '@/components/common/StatusBadge'
import { useT } from '@/i18n'

/** One lineage note in the graph (06 8.1). */
export type EntityData = {
  name: string
  title: string
  /** The column label of the note's type, in the UI language. */
  typeLabel: string
  status: string | null
  color: CanvasPresetColor | null
  /** The selected node. */
  focused: boolean
  /** Outside the selected node's ancestors and descendants. */
  dimmed: boolean
}
export type EntityNode = Node<EntityData, 'entity'>

/** Read-only card: name, title, type label and status badge; target on the left, source on the right. */
export function EntityNodeView({ data }: NodeProps<EntityNode>) {
  const t = useT()
  return (
    <div
      data-testid="entity-node"
      data-focused={data.focused}
      data-dimmed={data.dimmed}
      className={[
        'flex h-full w-full flex-col gap-1 rounded-md border bg-surface px-3 py-2 text-fg shadow-sm transition-opacity',
        data.focused ? 'border-accent ring-2 ring-accent' : 'border-border',
        data.dimmed ? 'opacity-25' : 'opacity-100',
      ].join(' ')}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div className="truncate text-sm font-semibold">{data.name}</div>
      <div className="line-clamp-2 min-h-0 flex-1 text-sm text-muted">{data.title}</div>
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-xs text-muted">{data.typeLabel}</span>
        <StatusBadge status={data.status} color={data.color} emptyLabel={t('lineage.statusNone')} />
      </div>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  )
}
