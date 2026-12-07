// Plain SVG bar chart for `view: {type: "bar", x, y}` presets (06 9.3, D-21):
// one horizontal bar per category, its value written next to it, one colour
// (--accent through the .bar class of tables.css).

import type { Json, PresetColumn } from '@/api/types'
import { cellText } from '@/lib/columns'

/** Above this many categories only the table is shown (06 9.3, 검토 필요). */
export const BAR_CHART_MAX_CATEGORIES = 50

export type BarDatum = { label: string; value: number }

const ROW_HEIGHT = 24
const BAR_HEIGHT = 16
const LABEL_WIDTH = 160
const VALUE_WIDTH = 72
const BAR_AREA = 420
const WIDTH = LABEL_WIDTH + BAR_AREA + VALUE_WIDTH
const PADDING = 4
const LABEL_MAX_CHARS = 24

function labelOf(cell: Json | undefined): string {
  if (typeof cell === 'object' && cell !== null && !Array.isArray(cell) && typeof cell.name === 'string')
    return cell.name
  return cellText(cell, 'text')
}

/** Bars from the `x` (category) and `y` (number) columns; rows whose y is not a number are skipped. */
export function barChartData(
  columns: readonly PresetColumn[],
  rows: readonly Json[][],
  x: string,
  y: string,
): BarDatum[] {
  const xIndex = columns.findIndex((column) => column.key === x)
  const yIndex = columns.findIndex((column) => column.key === y)
  if (xIndex === -1 || yIndex === -1) return []
  return rows.flatMap((row) => {
    const value = row[yIndex]
    return typeof value === 'number' && Number.isFinite(value) ? [{ label: labelOf(row[xIndex]), value }] : []
  })
}

function formatValue(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toPrecision(4)
}

function shorten(text: string): string {
  return text.length > LABEL_MAX_CHARS ? `${text.slice(0, LABEL_MAX_CHARS - 1)}…` : text
}

export type BarChartProps = {
  data: readonly BarDatum[]
  /** Accessible name of the chart. */
  label: string
  className?: string
}

/** Returns null for more than BAR_CHART_MAX_CATEGORIES bars; the caller says why. */
export function BarChart({ data, label, className = '' }: BarChartProps) {
  if (data.length === 0 || data.length > BAR_CHART_MAX_CATEGORIES) return null
  const max = Math.max(...data.map((datum) => datum.value), 0)
  const height = data.length * ROW_HEIGHT + PADDING * 2
  const scale = (value: number): number => (max > 0 && value > 0 ? (value / max) * BAR_AREA : 0)

  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${WIDTH} ${height}`}
      className={`bar-chart w-full max-w-3xl ${className}`}
    >
      {data.map((datum, index) => {
        const top = PADDING + index * ROW_HEIGHT
        const width = scale(datum.value)
        const middle = top + ROW_HEIGHT / 2
        return (
          <g key={`${index}-${datum.label}`} data-testid="bar">
            <title>{`${datum.label}: ${formatValue(datum.value)}`}</title>
            <text className="bar-label" x={LABEL_WIDTH - 8} y={middle} textAnchor="end" dominantBaseline="middle">
              {shorten(datum.label)}
            </text>
            <rect
              className="bar"
              x={LABEL_WIDTH}
              y={top + (ROW_HEIGHT - BAR_HEIGHT) / 2}
              width={width}
              height={BAR_HEIGHT}
              rx={2}
            />
            <text className="bar-value" x={LABEL_WIDTH + width + 6} y={middle} dominantBaseline="middle">
              {formatValue(datum.value)}
            </text>
          </g>
        )
      })}
    </svg>
  )
}
