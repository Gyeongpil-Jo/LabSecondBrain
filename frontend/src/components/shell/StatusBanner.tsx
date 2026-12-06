import { Link } from 'react-router'
import type { ServerEventsState } from '@/api/events'
import type { GitState, Status } from '@/api/types'
import { buttonClass, toneClass, type Tone } from '@/components/common/styles'
import { translate, useLanguage, type Language, type MessageKey } from '@/i18n'

export type BannerAction = { label: string; to?: string; onClick?: () => void }
export type Banner = { id: string; tone: Exclude<Tone, 'success'>; text: string; action?: BannerAction }

type GitProblem = Exclude<GitState, 'ok'>
const GIT_CAUSE: Readonly<Record<GitProblem, Extract<MessageKey, `banner.git${string}`>>> = {
  locked: 'banner.gitLocked',
  detached_head: 'banner.gitDetachedHead',
  operation_in_progress: 'banner.gitOperationInProgress',
  unsupported_layout: 'banner.gitUnsupportedLayout',
  unsafe_config: 'banner.gitUnsafeConfig',
}

/** Why a Git state stops automatic writes (banner and Settings > Git), or null for `ok`. */
export function gitProblemText(language: Language, state: GitState): string | null {
  return state === 'ok' ? null : translate(language, GIT_CAUSE[state])
}

type ReasonKey = Extract<MessageKey, 'banner.policyError' | 'banner.auditDegraded' | `banner.vault${string}`>
const SUSPENSION_REASON: Readonly<Record<string, ReasonKey>> = {
  policy_error: 'banner.policyError',
  audit_degraded: 'banner.auditDegraded',
  vault_read_only: 'banner.vaultReadOnly',
  vault_unavailable: 'banner.vaultUnavailable',
  vault_adoption_required: 'banner.vaultAdoptionRequired',
}

function isGitProblem(state: string): state is GitProblem {
  return Object.hasOwn(GIT_CAUSE, state)
}

/**
 * The `reason` param of the writes_suspended, snapshot_failed and batch_commit_failed notifications
 * (core/vault_writer.py `_suspension_reason`): `vault_<condition>`, `policy_error`, `audit_degraded`
 * or `git_<state>`. Null for any other value, which the caller shows as sent.
 */
export function suspensionReasonText(language: Language, reason: string): string | null {
  const key = Object.hasOwn(SUSPENSION_REASON, reason) ? SUSPENSION_REASON[reason] : undefined
  if (key !== undefined) return translate(language, key)
  const git = reason.startsWith('git_') ? reason.slice('git_'.length) : ''
  return isGitProblem(git) ? translate(language, GIT_CAUSE[git]) : null
}

/** 06 2.4: why automatic writes are suspended, or null when git, audit and policy are all fine. */
export function writesSuspendedCause(status: Status, language: Language): string | null {
  const causes: string[] = []
  const git = gitProblemText(language, status.git)
  if (git !== null) causes.push(git)
  if (status.audit !== 'ok') causes.push(translate(language, 'banner.auditDegraded'))
  if (status.policy !== 'ok') causes.push(translate(language, 'banner.policyError'))
  return causes.length === 0 ? null : causes.join(', ')
}

export const PROFILE_SETTINGS_URL = '/settings?tab=profiles'

/** The top banners of 06 2.4 and 2.3 for one status and connection state, most severe first. */
export function statusBanners(
  status: Status,
  events: Pick<ServerEventsState, 'disconnectedLong' | 'staleVersion'>,
  language: Language,
  reload: () => void = () => window.location.reload(),
): Banner[] {
  const banners: Banner[] = []
  const cause = writesSuspendedCause(status, language)
  if (cause !== null) {
    banners.push({
      id: 'writes-suspended',
      tone: 'critical',
      text: translate(language, 'banner.writesSuspended', { cause }),
    })
  }
  if (status.vault === 'read_only') {
    banners.push({ id: 'read-only', tone: 'warning', text: translate(language, 'banner.readOnly') })
  }
  if (events.disconnectedLong) {
    banners.push({ id: 'disconnected', tone: 'warning', text: translate(language, 'banner.disconnected') })
  }
  if (status.active_profile === null) {
    banners.push({
      id: 'no-profile',
      tone: 'warning',
      text: translate(language, 'banner.noProfile'),
      action: { label: translate(language, 'banner.chooseProfile'), to: PROFILE_SETTINGS_URL },
    })
  }
  if (status.index === 'building') {
    banners.push({ id: 'index-building', tone: 'info', text: translate(language, 'banner.indexBuilding') })
  }
  if (events.staleVersion) {
    banners.push({
      id: 'new-version',
      tone: 'info',
      text: translate(language, 'banner.newVersion'),
      action: { label: translate(language, 'banner.reload'), onClick: reload },
    })
  }
  return banners
}

export type StatusBannerProps = {
  status: Status
  events: Pick<ServerEventsState, 'disconnectedLong' | 'staleVersion'>
}

/** The stacked status strips under the header. */
export function StatusBanner({ status, events }: StatusBannerProps) {
  const language = useLanguage()
  const banners = statusBanners(status, events, language)
  if (banners.length === 0) return null
  return (
    <div className="flex flex-col">
      {banners.map((banner) => (
        <div
          key={banner.id}
          role={banner.tone === 'critical' ? 'alert' : 'status'}
          data-banner={banner.id}
          className={`flex items-center gap-3 border-b px-4 py-1.5 text-sm ${toneClass[banner.tone]}`}
        >
          <span className="min-w-0 flex-1">{banner.text}</span>
          {banner.action?.to !== undefined && (
            <Link to={banner.action.to} className={`${buttonClass.ghost} py-0.5`}>
              {banner.action.label}
            </Link>
          )}
          {banner.action?.onClick !== undefined && (
            <button type="button" className={`${buttonClass.ghost} py-0.5`} onClick={banner.action.onClick}>
              {banner.action.label}
            </button>
          )}
        </div>
      ))}
    </div>
  )
}
