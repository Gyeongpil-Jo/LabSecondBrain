import { useMemo, useState, type ReactNode } from 'react'
import { useT } from '@/i18n'
import { diffLines, exceedsDiffLimit, type DiffHunk } from '@/lib/diff'

export type DiffViewProps = {
  /** Left/old text, e.g. the disk version. */
  before: string
  /** Right/new text, e.g. my buffer or the proposed content. */
  after: string
  beforeLabel?: string
  afterLabel?: string
  /** Unchanged lines kept around each change; longer unchanged runs fold. Default 3. */
  context?: number
  className?: string
}

type Row =
  | { kind: 'line'; op: DiffHunk['op']; text: string; oldNo: number | null; newNo: number | null }
  | { kind: 'fold'; id: string; count: number; rows: Row[] }

const SIGN = { equal: ' ', add: '+', remove: '-' } as const
const ROW_TONE = { equal: '', add: 'bg-success/10', remove: 'bg-critical/10' } as const

function hunkRows(hunk: DiffHunk): Row[] {
  return hunk.lines.map((text, i) => ({
    kind: 'line',
    op: hunk.op,
    text,
    oldNo: hunk.op === 'add' ? null : hunk.oldStart + i,
    newNo: hunk.op === 'remove' ? null : hunk.newStart + i,
  }))
}

function buildRows(hunks: DiffHunk[], context: number): Row[] {
  const rows: Row[] = []
  hunks.forEach((hunk, index) => {
    const lines = hunkRows(hunk)
    const keepHead = index === 0 ? 0 : context
    const keepTail = index === hunks.length - 1 ? 0 : context
    if (hunk.op !== 'equal' || lines.length <= keepHead + keepTail + 1) {
      rows.push(...lines)
      return
    }
    rows.push(...lines.slice(0, keepHead))
    const folded = lines.slice(keepHead, lines.length - keepTail)
    rows.push({ kind: 'fold', id: `fold-${index}`, count: folded.length, rows: folded })
    rows.push(...lines.slice(lines.length - keepTail))
  })
  return rows
}

/** Line diff of two texts (06 5.4). Over DIFF_MAX_LINES lines it shows both texts side by side instead. */
export function DiffView({ before, after, beforeLabel, afterLabel, context = 3, className = '' }: DiffViewProps) {
  const t = useT()
  const tooLarge = useMemo(() => exceedsDiffLimit(before, after), [before, after])
  const hunks = useMemo(() => (tooLarge ? [] : diffLines(before, after)), [before, after, tooLarge])
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const leftLabel = beforeLabel ?? t('diff.before')
  const rightLabel = afterLabel ?? t('diff.after')

  if (tooLarge) {
    return (
      <div className={className}>
        <p className="mb-2 text-sm text-muted">{t('diff.tooLarge')}</p>
        <div className="grid grid-cols-2 gap-2">
          {[
            [leftLabel, before],
            [rightLabel, after],
          ].map(([label, text]) => (
            <figure key={label} className="min-w-0 rounded-md border border-border">
              <figcaption className="border-b border-border px-3 py-1.5 text-xs text-muted">{label}</figcaption>
              <pre className="max-h-[60vh] overflow-auto p-3 font-mono text-xs whitespace-pre">{text}</pre>
            </figure>
          ))}
        </div>
      </div>
    )
  }

  if (hunks.every((hunk) => hunk.op === 'equal')) {
    return <p className={`text-sm text-muted ${className}`}>{t('diff.identical')}</p>
  }

  const rows = buildRows(hunks, context)
  const renderRow = (row: Row, key: string): ReactNode => {
    if (row.kind === 'fold') {
      if (expanded.has(row.id)) return row.rows.map((inner, i) => renderRow(inner, `${key}-${i}`))
      return (
        <div key={key} className="bg-surface-alt px-3 py-0.5 text-center">
          <button
            type="button"
            className="text-xs text-muted hover:text-fg"
            onClick={() => setExpanded((previous) => new Set(previous).add(row.id))}
          >
            {t('diff.showUnchanged', { count: row.count })}
          </button>
        </div>
      )
    }
    return (
      <div key={key} className={`flex ${ROW_TONE[row.op]}`} data-op={row.op}>
        <span className="w-10 shrink-0 pr-2 text-right text-muted select-none">{row.oldNo ?? ''}</span>
        <span className="w-10 shrink-0 pr-2 text-right text-muted select-none">{row.newNo ?? ''}</span>
        <span className="w-4 shrink-0 text-muted select-none" aria-hidden="true">
          {SIGN[row.op]}
        </span>
        {row.op !== 'equal' && (
          <span className="sr-only">{row.op === 'add' ? t('diff.added') : t('diff.removed')}</span>
        )}
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{row.text}</span>
      </div>
    )
  }

  return (
    <div className={`overflow-auto rounded-md border border-border font-mono text-xs ${className}`}>
      <div className="flex gap-4 border-b border-border px-3 py-1.5 font-sans text-xs text-muted">
        <span>− {leftLabel}</span>
        <span>+ {rightLabel}</span>
      </div>
      <div className="py-1">{rows.map((row, i) => renderRow(row, String(i)))}</div>
    </div>
  )
}
