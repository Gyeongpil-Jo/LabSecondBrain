import { hashKey, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { previewRollback, rollbackBatch } from '@/api/git'
import type { RollbackConflictReason, RollbackResult, RollbackSkipReason } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { useT, type PlainMessageKey } from '@/i18n'

const REASON_KEYS: Readonly<Record<RollbackSkipReason | RollbackConflictReason, PlainMessageKey>> = {
  already_gone: 'overview.reasonAlreadyGone',
  already_reverted: 'overview.reasonAlreadyReverted',
  modified_after_batch: 'overview.reasonModifiedAfterBatch',
  missing: 'overview.reasonMissing',
  unsupported_change: 'overview.reasonUnsupportedChange',
}

function reasonKey(reason: string): PlainMessageKey | null {
  return Object.prototype.hasOwnProperty.call(REASON_KEYS, reason) ? REASON_KEYS[reason as RollbackSkipReason] : null
}

/** reverted, skipped and conflicts with the message of each reason (06 6.3); preview and result share it. */
export function RollbackSummary({ result }: { result: RollbackResult }) {
  const t = useT()
  const reasonText = (reason: string): string => {
    const key = reasonKey(reason)
    return key === null ? reason : t(key)
  }
  return (
    <div className="flex flex-col gap-3 text-sm">
      <section aria-label={t('overview.reverted', { count: result.reverted.length })}>
        <h3 className="font-medium">{t('overview.reverted', { count: result.reverted.length })}</h3>
        <ul className="mt-1 flex flex-col gap-0.5">
          {result.reverted.map((path) => (
            <li key={path} className="font-mono text-xs">
              {path}
            </li>
          ))}
        </ul>
      </section>
      {result.skipped.length > 0 && (
        <section aria-label={t('overview.skipped', { count: result.skipped.length })}>
          <h3 className="font-medium">{t('overview.skipped', { count: result.skipped.length })}</h3>
          <ul className="mt-1 flex flex-col gap-1">
            {result.skipped.map((item) => (
              <li key={item.path}>
                <span className="font-mono text-xs">{item.path}</span>
                <span className="ml-2 text-xs text-muted">{reasonText(item.reason)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {result.conflicts.length > 0 && (
        <section aria-label={t('overview.conflicts', { count: result.conflicts.length })}>
          <h3 className="font-medium text-warning">{t('overview.conflicts', { count: result.conflicts.length })}</h3>
          <ul className="mt-1 flex flex-col gap-1">
            {result.conflicts.map((item) => (
              <li key={item.path}>
                <span className="font-mono text-xs">{item.path}</span>
                <span className="ml-2 text-xs text-muted">{reasonText(item.reason)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

/**
 * 06 6.3: the rollback preview (GET /api/git/rollback/preview) opens first; the
 * rollback runs only after the explicit confirmation and shows its result the same way.
 * There is no force option: conflicts stay as they are.
 */
export function RollbackDialog({ batchId, onClose }: { batchId: string; onClose: () => void }) {
  const t = useT()
  const client = useQueryClient()
  const gate = useFeatureGates().write
  const previewKey = keys.rollbackPreview(batchId)
  const rollback = useMutation({
    mutationFn: () => rollbackBatch(batchId),
    onSuccess: () => {
      // The used preview would answer 409 rollback_not_applicable now; the result replaces it.
      const previewHash = hashKey(previewKey)
      void client.invalidateQueries({ queryKey: ['git'], predicate: (query) => query.queryHash !== previewHash })
      void client.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const preview = useQuery({
    queryKey: previewKey,
    queryFn: ({ signal }) => previewRollback(batchId, signal),
    staleTime: 0,
    enabled: !rollback.isPending && !rollback.isSuccess,
  })
  const result = rollback.data
  const nothing = preview.data !== undefined && preview.data.reverted.length === 0
  return (
    <Dialog
      open
      onClose={onClose}
      title={result === undefined ? t('overview.rollbackTitle') : t('overview.rollbackResultTitle')}
      description={t('overview.rollbackDescription', { batchId })}
      size="lg"
      footer={
        result === undefined ? (
          <>
            <button type="button" className={buttonClass.secondary} onClick={onClose}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className={buttonClass.danger}
              disabled={!preview.isSuccess || nothing || rollback.isPending || gate !== null}
              title={gate ?? undefined}
              onClick={() => rollback.mutate()}
            >
              {rollback.isPending ? t('overview.rollbackRunning') : t('overview.rollbackConfirm')}
            </button>
          </>
        ) : (
          <button type="button" className={buttonClass.primary} onClick={onClose}>
            {t('common.close')}
          </button>
        )
      }
    >
      {preview.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {preview.isError && <ErrorPanel error={preview.error} onRetry={() => void preview.refetch()} />}
      {result === undefined && preview.data !== undefined && (
        <>
          {nothing && <p className="mb-3 text-sm text-muted">{t('overview.rollbackNothing')}</p>}
          <RollbackSummary result={preview.data} />
        </>
      )}
      {rollback.isError && <ErrorPanel className="mt-3" error={rollback.error} />}
      {result !== undefined && (
        <>
          {result.commit !== null && (
            <p className="mb-3 font-mono text-xs text-muted">
              {t('overview.rollbackCommit', { commit: result.commit })}
            </p>
          )}
          <RollbackSummary result={result} />
        </>
      )}
    </Dialog>
  )
}
