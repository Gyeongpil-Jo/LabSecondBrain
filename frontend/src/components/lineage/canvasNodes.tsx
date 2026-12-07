// Node renderers of the JSON Canvas board (06 8.3). Every node has four `source` handles named
// after the sides (the board runs in ConnectionMode.Loose) and a resizer while selected.

import { Handle, NodeResizer, Position, type NodeProps, type NodeTypes } from '@xyflow/react'
import { ExternalLink, FileQuestion, FileText, LayoutDashboard } from 'lucide-react'
import {
  createContext,
  lazy,
  Suspense,
  useContext,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { attachmentFileUrl } from '@/api/attachments'
import type { CanvasFileInfo } from '@/api/types'
import { buttonClass, linkClass } from '@/components/common/styles'
import { useT } from '@/i18n'
import { cssColor, SIDES, type FlowNode, type Side } from '@/lib/canvasFlow'
import { canvasUrl, navigateTo, openNote } from '@/nav'

/** Canvas text is note Markdown (06 3.4, 8.3); the preview loads on first use (06 2.1). */
const MarkdownPreview = lazy(() =>
  import('@/components/markdown/MarkdownPreview').then((module) => ({ default: module.MarkdownPreview })),
)

export type CanvasBoardContextValue = {
  /** CanvasDoc.files plus the files of cards added on screen. */
  files: Readonly<Record<string, CanvasFileInfo>>
  readOnly: boolean
  onTextChange: (nodeId: string, text: string) => void
}

export const CanvasBoardContext = createContext<CanvasBoardContextValue>({
  files: {},
  readOnly: true,
  onTextChange: () => {},
})

const POSITION: Readonly<Record<Side, Position>> = {
  top: Position.Top,
  right: Position.Right,
  bottom: Position.Bottom,
  left: Position.Left,
}
const MIN_SIZE = 40
const SAFE_URL = /^https?:\/\//i
/** Group background sizing per backgroundStyle (06 8.3); absent means cover. */
const BACKGROUND_STYLE: Readonly<Record<string, CSSProperties>> = {
  cover: { backgroundSize: 'cover', backgroundRepeat: 'no-repeat', backgroundPosition: 'center' },
  ratio: { backgroundSize: 'contain', backgroundRepeat: 'no-repeat', backgroundPosition: 'center' },
  repeat: { backgroundRepeat: 'repeat' },
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function basename(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1)
}

/** Shared frame: border colour from the card colour, resizer and the four side handles. */
function CanvasFrame({
  node,
  selected,
  className = '',
  style,
  children,
}: {
  node: NodeProps<FlowNode>
  selected: boolean
  className?: string
  style?: CSSProperties
  children: ReactNode
}) {
  const { readOnly } = useContext(CanvasBoardContext)
  const color = cssColor(node.data.canvas.color)
  return (
    <div
      data-testid={`canvas-node-${node.data.canvas.type}`}
      className={`canvas-node h-full w-full overflow-hidden rounded-md border-2 ${
        selected ? 'ring-2 ring-accent' : ''
      } ${className}`}
      style={{ ...(color === undefined ? {} : { borderColor: color }), ...style }}
    >
      <NodeResizer isVisible={selected && !readOnly} minWidth={MIN_SIZE} minHeight={MIN_SIZE} />
      {children}
      {SIDES.map((side) => (
        <Handle key={side} id={side} type="source" position={POSITION[side]} isConnectable={!readOnly} />
      ))}
    </div>
  )
}

export function CanvasTextNode(props: NodeProps<FlowNode>) {
  const t = useT()
  const { readOnly, onTextChange } = useContext(CanvasBoardContext)
  const [draft, setDraft] = useState<string | null>(null)
  const value = text(props.data.canvas.text)
  const commit = (): void => {
    if (draft !== null && draft !== value) onTextChange(props.id, draft)
    setDraft(null)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Escape') setDraft(null)
  }
  return (
    <CanvasFrame node={props} selected={props.selected} className="border-border bg-surface">
      {draft === null ? (
        <div
          className="canvas-text nowheel h-full overflow-auto px-3 py-2 text-sm text-fg"
          onDoubleClick={readOnly ? undefined : () => setDraft(value)}
        >
          <Suspense fallback={<div className="whitespace-pre-wrap">{value}</div>}>
            <MarkdownPreview source={value} variant="note" />
          </Suspense>
        </div>
      ) : (
        <textarea
          aria-label={t('lineage.textEdit')}
          className="nodrag nowheel h-full w-full resize-none bg-surface px-3 py-2 text-sm text-fg focus:outline-none"
          value={draft}
          autoFocus
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commit}
          onKeyDown={onKeyDown}
        />
      )}
    </CanvasFrame>
  )
}

function FileCard({ file, info }: { file: string; info: CanvasFileInfo | undefined }) {
  const t = useT()
  if (info === undefined || info.kind === 'missing' || info.path === null) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-1 px-3 text-center text-sm text-muted">
        <FileQuestion size={18} aria-hidden="true" />
        <span>{t('lineage.fileMissing', { file })}</span>
      </div>
    )
  }
  const path = info.path
  if (info.kind === 'image') {
    return <img src={attachmentFileUrl(path)} alt={file} draggable={false} className="h-full w-full object-contain" />
  }
  if (info.kind === 'note') {
    return (
      <div className="flex h-full flex-col gap-1 px-3 py-2">
        <div className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <FileText size={14} aria-hidden="true" className="shrink-0 text-muted" />
          <span className="truncate">{info.title ?? basename(path)}</span>
        </div>
        {info.type !== null && <span className="text-xs text-muted">{info.type}</span>}
        <span className="truncate font-mono text-xs text-muted">{path}</span>
        <button
          type="button"
          className={`${buttonClass.ghost} nodrag mt-auto self-start`}
          onClick={() => openNote(path)}
        >
          {t('lineage.openNote')}
        </button>
      </div>
    )
  }
  if (info.kind === 'canvas') {
    return (
      <div className="flex h-full flex-col gap-1 px-3 py-2">
        <div className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <LayoutDashboard size={14} aria-hidden="true" className="shrink-0 text-muted" />
          <span className="truncate">{basename(path)}</span>
        </div>
        <button
          type="button"
          className={`${buttonClass.ghost} nodrag mt-auto self-start`}
          onClick={() => navigateTo(canvasUrl(path))}
        >
          {t('lineage.openCanvas')}
        </button>
      </div>
    )
  }
  return <div className="truncate px-3 py-2 font-mono text-sm text-fg">{basename(path)}</div>
}

export function CanvasFileNode(props: NodeProps<FlowNode>) {
  const { files } = useContext(CanvasBoardContext)
  const file = text(props.data.canvas.file)
  return (
    <CanvasFrame node={props} selected={props.selected} className="border-border bg-surface">
      <FileCard file={file} info={files[file]} />
    </CanvasFrame>
  )
}

export function CanvasLinkNode(props: NodeProps<FlowNode>) {
  const t = useT()
  const url = text(props.data.canvas.url)
  return (
    <CanvasFrame node={props} selected={props.selected} className="border-border bg-surface">
      <div className="flex h-full flex-col gap-2 px-3 py-2">
        <span className="font-mono text-xs break-all text-fg">{url}</span>
        {SAFE_URL.test(url) && (
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className={`${linkClass} nodrag inline-flex items-center gap-1 text-sm`}
          >
            <ExternalLink size={14} aria-hidden="true" />
            {t('lineage.openLink')}
          </a>
        )}
      </div>
    </CanvasFrame>
  )
}

export function CanvasGroupNode(props: NodeProps<FlowNode>) {
  const { files } = useContext(CanvasBoardContext)
  const canvas = props.data.canvas
  const background = files[text(canvas.background)]
  const style: CSSProperties =
    background?.kind === 'image' && background.path !== null
      ? {
          backgroundImage: `url("${attachmentFileUrl(background.path)}")`,
          ...(BACKGROUND_STYLE[text(canvas.backgroundStyle)] ?? BACKGROUND_STYLE.cover),
        }
      : {}
  return (
    <CanvasFrame node={props} selected={props.selected} className="canvas-group border-border" style={style}>
      {text(canvas.label) !== '' && (
        <span className="canvas-group-label block truncate px-2 py-1 text-sm font-medium text-muted">
          {text(canvas.label)}
        </span>
      )}
    </CanvasFrame>
  )
}

export function CanvasUnknownNode(props: NodeProps<FlowNode>) {
  const t = useT()
  return (
    <CanvasFrame node={props} selected={props.selected} className="border-dashed border-border bg-surface-alt">
      <div className="flex h-full items-center justify-center px-2 text-center text-xs text-muted">
        {t('lineage.unknownType', { type: String(props.data.canvas.type ?? '') })}
      </div>
    </CanvasFrame>
  )
}

/** Module scope: a new object per render would remount every node. */
export const canvasNodeTypes = {
  'canvas-text': CanvasTextNode,
  'canvas-file': CanvasFileNode,
  'canvas-link': CanvasLinkNode,
  'canvas-group': CanvasGroupNode,
  'canvas-unknown': CanvasUnknownNode,
} satisfies NodeTypes
