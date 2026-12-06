import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useState } from 'react'
import { suggestLinks } from '@/api/approvals'
import { useDecks, trackBLabel } from '@/components/approvals/decks'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { errorMessage, useLanguage, useT } from '@/i18n'
import { pushNotice } from '@/lib/store'

export type SuggestDialogProps = { open: boolean; onClose: () => void }

/** "추천 실행": choose a deck and POST /api/approvals/suggest (06 6.4). */
export function SuggestDialog({ open, onClose }: SuggestDialogProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const decks = useDecks(open)
  const [started, setStarted] = useState<ReadonlySet<string>>(new Set())

  const run = useMutation({
    mutationFn: (sourcePath: string) => suggestLinks(sourcePath),
    onSuccess: (result, sourcePath) => {
      trackJob(client, result.job, language)
      setStarted((current) => new Set(current).add(sourcePath))
    },
    onError: (error) => pushNotice('critical', errorMessage(language, error)),
  })

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t('approvals.suggestTitle')}
      description={t('approvals.suggestDescription')}
      size="lg"
    >
      {decks.isPending ? (
        <div className="h-24 animate-pulse rounded-md bg-surface-alt" aria-busy="true" />
      ) : decks.isError ? (
        <ErrorPanel error={decks.error} onRetry={() => void decks.refetch()} />
      ) : decks.data.length === 0 ? (
        <EmptyState title={t('approvals.suggestEmpty')} />
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {decks.data.map((deck) => {
            const done = started.has(deck.sourcePath)
            const blocked = gates.suggest
            return (
              <li key={deck.path} className="flex items-center gap-3 py-2">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{deck.title}</p>
                  <p className="truncate font-mono text-xs text-muted" title={deck.sourcePath}>
                    {deck.sourcePath}
                  </p>
                </div>
                <span className="shrink-0 text-xs text-muted">{trackBLabel(t, deck.status)}</span>
                <button
                  type="button"
                  className={buttonClass.secondary}
                  disabled={blocked !== null || done || (run.isPending && run.variables === deck.sourcePath)}
                  title={blocked ?? undefined}
                  aria-label={`${done ? t('approvals.suggestStarted') : t('approvals.suggestRun')}: ${deck.title}`}
                  onClick={() => run.mutate(deck.sourcePath)}
                >
                  <Play size={14} aria-hidden="true" />
                  {done ? t('approvals.suggestStarted') : t('approvals.suggestRun')}
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Dialog>
  )
}
