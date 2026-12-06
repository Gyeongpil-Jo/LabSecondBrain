import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ListChecks, RefreshCw } from 'lucide-react'
import { runAudit } from '@/api/audit'
import { rescanPpt } from '@/api/ppt'
import type { JobResponse } from '@/api/types'
import { buttonClass } from '@/components/common/styles'
import { trackJob } from '@/components/shell/JobTray'
import { useFeatureGates } from '@/components/shell/useFeatureGates'
import { errorMessage, useLanguage, useT } from '@/i18n'
import { pushNotice } from '@/lib/store'

/**
 * "Run the vault audit" and "Rescan the PPT folder" (06 6.3). The 202 job goes
 * into the JobTray; a deduplicated job is reported as already queued.
 */
export function AuditActions({ only }: { only?: 'audit' | 'ppt' }) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const gates = useFeatureGates()
  const handlers = {
    onSuccess: ({ job }: JobResponse) => trackJob(client, job, language),
    onError: (error: unknown) => pushNotice('critical', errorMessage(language, error)),
  }
  const audit = useMutation({ mutationFn: runAudit, ...handlers })
  const rescan = useMutation({ mutationFn: rescanPpt, ...handlers })
  return (
    <div className="flex flex-wrap gap-2">
      {only !== 'ppt' && (
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={gates.auditRun !== null || audit.isPending}
          title={gates.auditRun ?? undefined}
          onClick={() => audit.mutate()}
        >
          <ListChecks size={14} aria-hidden="true" />
          {t('overview.runAudit')}
        </button>
      )}
      {only !== 'audit' && (
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={gates.pptRescan !== null || rescan.isPending}
          title={gates.pptRescan ?? undefined}
          onClick={() => rescan.mutate()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          {t('overview.rescanPpt')}
        </button>
      )}
    </div>
  )
}
