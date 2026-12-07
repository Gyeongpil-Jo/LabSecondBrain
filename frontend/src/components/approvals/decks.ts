// The deck list of the suggest run and the deck filter (06 6.4): PPT knowledge
// notes carry title, source_path and track_b_status (03 5.6).

import { useQuery } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { queryTable } from '@/api/tables'
import type { Json, TableQuery, TableResult } from '@/api/types'
import type { Translate } from '@/i18n'

export const DECK_QUERY: TableQuery = {
  type: 'ppt_knowledge',
  columns: ['title', 'source_path', 'track_b_status'],
  sort: [{ field: 'title', direction: 'asc' }],
}

export type TrackBStatus = 'not_run' | 'disabled' | 'incomplete' | 'done'

export type Deck = { path: string; title: string; sourcePath: string; status: TrackBStatus | null }

/** Decks that still need a run come first (06 6.4). */
const STATUS_ORDER: Record<TrackBStatus, number> = { not_run: 0, disabled: 1, incomplete: 2, done: 3 }
const UNKNOWN_STATUS_ORDER = 4

function text(value: Json | undefined): string {
  return typeof value === 'string' ? value : ''
}

function status(value: Json | undefined): TrackBStatus | null {
  return value === 'not_run' || value === 'disabled' || value === 'incomplete' || value === 'done' ? value : null
}

/** Rows of the knowledge-note table as decks: those without a source path are dropped; stable order. */
export function decksOf(result: TableResult): Deck[] {
  const decks = result.rows
    .map((row) => ({
      path: row.path,
      title: text(row.values.title) || row.name,
      sourcePath: text(row.values.source_path),
      status: status(row.values.track_b_status),
    }))
    .filter((deck) => deck.sourcePath !== '')
  const rank = (deck: Deck): number => (deck.status === null ? UNKNOWN_STATUS_ORDER : STATUS_ORDER[deck.status])
  return decks
    .map((deck, index) => ({ deck, index }))
    .sort((a, b) => rank(a.deck) - rank(b.deck) || a.index - b.index)
    .map(({ deck }) => deck)
}

export function trackBLabel(t: Translate, value: TrackBStatus | null): string {
  switch (value) {
    case 'not_run':
      return t('approvals.trackBNotRun')
    case 'disabled':
      return t('approvals.trackBDisabled')
    case 'incomplete':
      return t('approvals.trackBIncomplete')
    case 'done':
      return t('approvals.trackBDone')
    case null:
      return t('approvals.trackBUnknown')
  }
}

export function useDecks(enabled = true) {
  return useQuery({
    queryKey: keys.tableQuery(DECK_QUERY),
    queryFn: ({ signal }) => queryTable(DECK_QUERY, signal),
    select: decksOf,
    enabled,
  })
}
