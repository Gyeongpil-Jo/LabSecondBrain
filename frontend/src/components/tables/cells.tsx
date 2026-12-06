// Cell rendering by column kind (06 9.2 table).

import type { Json } from '@/api/types'
import { NoteLink } from '@/components/common/NoteLink'
import { hostPath } from '@/components/common/PathText'
import { useT } from '@/i18n'
import { cellText, isBlank, isUncertain, linkTargets, type ColumnSpec } from '@/lib/columns'

const CHIP_CLASS = 'inline-flex items-center rounded border border-border bg-surface-alt px-1.5 text-xs'

export function StatusBadge({ value, color }: { value: string; color: string | null | undefined }) {
  return (
    <span className="table-status-badge" data-color={color ?? undefined}>
      {value}
    </span>
  )
}

export function UncertainMark() {
  const t = useT()
  return (
    <span className="table-uncertain" title={t('tables.uncertain')} aria-label={t('tables.uncertain')}>
      ⟦?⟧
    </span>
  )
}

export type CellValueProps = {
  value: Json | undefined
  spec: Pick<ColumnSpec, 'kind' | 'type' | 'statusColors'>
  /** The note holding the value, for relative link targets. */
  from?: string
  /** Host display root of the raw data folder, for the tooltip of `path` cells. */
  rawRoot?: string | null
}

/** One cell's content. Blank values draw nothing, ⟦?⟧ draws the "needs checking" mark. */
export function CellValue({ value, spec, from, rawRoot }: CellValueProps) {
  const t = useT()
  if (isUncertain(value)) return <UncertainMark />
  if (isBlank(value)) return null

  switch (spec.kind) {
    case 'boolean':
      return typeof value === 'boolean' ? (
        <>{value ? t('tables.yes') : t('tables.no')}</>
      ) : (
        <>{cellText(value, 'text')}</>
      )
    case 'enum': {
      const text = cellText(value, 'enum')
      return <StatusBadge value={text} color={spec.statusColors?.[text]} />
    }
    case 'link':
      return (
        <span className="inline-flex flex-wrap gap-1">
          {linkTargets(value).map((target, index) => (
            <span key={`${index}-${target}`} className={CHIP_CLASS}>
              <NoteLink name={target} from={from} />
            </span>
          ))}
        </span>
      )
    case 'list':
      return (
        <span className="inline-flex flex-wrap gap-1">
          {(Array.isArray(value) ? value : [value ?? null]).map((item, index) =>
            isUncertain(item) ? (
              <UncertainMark key={index} />
            ) : (
              <span key={index} className={CHIP_CLASS}>
                {cellText(item, 'text')}
              </span>
            ),
          )}
        </span>
      )
    case 'text': {
      const text = cellText(value, 'text')
      if (spec.type === 'path') return <span title={hostPath(rawRoot, text)}>{text}</span>
      return <>{text}</>
    }
    case 'number':
    case 'date':
      return <>{cellText(value, spec.kind)}</>
  }
}
