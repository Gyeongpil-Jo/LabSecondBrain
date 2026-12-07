import { useQuery } from '@tanstack/react-query'
import { getGitStatus } from '@/api/git'
import { keys } from '@/api/keys'
import { getSettings } from '@/api/system'
import type { GitStatus } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { isAbsolutePathValue } from '@/components/common/PathText'
import { SnapshotList } from '@/components/overview/SnapshotList'
import { CopyButton } from '@/components/settings/CopyButton'
import { gitProblemText } from '@/components/shell/StatusBanner'
import { useLanguage, useT } from '@/i18n'

function quotePath(vaultPath: string): string {
  return /[\s'"$`\\]/.test(vaultPath) ? `'${vaultPath.replaceAll("'", "'\\''")}'` : vaultPath
}

/** The push command shown for the host (06 6.8); the vault path is used exactly as configured. */
export function pushCommand(vaultPath: string): string {
  return `git -C ${quotePath(vaultPath)} push`
}

/**
 * Lists the Git settings with their scope; the `local` and `worktree` ones are what makes the state
 * `unsafe_config` (core/git_manager.py reads them without includes). /api/git/status does not name
 * the keys, so the host command does.
 */
export function unsafeConfigCommand(vaultPath: string): string {
  return `git -C ${quotePath(vaultPath)} config --list --show-scope --no-includes`
}

/** 06 6.8 Git tab: repository state, the push command to run on the host (no push button) and the snapshots. */
export function GitTab() {
  const t = useT()
  const status = useQuery({ queryKey: keys.gitStatus(), queryFn: ({ signal }) => getGitStatus(signal) })
  const settings = useQuery({ queryKey: keys.settings(), queryFn: ({ signal }) => getSettings(signal) })
  return (
    <div className="flex flex-col gap-6">
      {status.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {status.isError && <ErrorPanel error={status.error} onRetry={() => void status.refetch()} />}
      {status.isSuccess && <GitState status={status.data} vaultPath={settings.data?.paths.vault ?? null} />}
      <section aria-labelledby="settings-git-snapshots" className="flex flex-col gap-2">
        <h3 id="settings-git-snapshots" className="text-base font-semibold">
          {t('settings.gitSnapshots')}
        </h3>
        <SnapshotList />
      </section>
    </div>
  )
}

function GitState({ status, vaultPath }: { status: GitStatus; vaultPath: string | null }) {
  const t = useT()
  const language = useLanguage()
  const none = t('settings.gitNone')
  const problem = gitProblemText(language, status.state)
  const rows: [string, string][] = [
    [t('settings.gitState'), status.state],
    [t('settings.gitBranch'), status.branch ?? none],
    [t('settings.gitHead'), status.head ?? none],
    [t('settings.gitDirty'), String(status.dirty_files)],
    [t('settings.gitRemotes'), status.remotes.length === 0 ? none : status.remotes.join(', ')],
    [t('settings.gitUpstream'), status.upstream ?? none],
    [t('settings.gitAhead'), status.ahead === null ? none : String(status.ahead)],
  ]
  const command = vaultPath === null ? null : pushCommand(vaultPath)
  return (
    <section className="flex flex-col gap-3 text-sm">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="font-mono text-xs">{value}</dd>
          </div>
        ))}
      </dl>
      {problem !== null && (
        <div role="alert" className="flex flex-col gap-1 rounded-md border border-critical/40 bg-critical/5 px-3 py-2">
          <p className="text-critical">{t('settings.gitStopped', { cause: problem })}</p>
          {status.state === 'unsafe_config' && (
            <>
              <p>{t('settings.gitUnsafeConfigHint')}</p>
              {vaultPath !== null && (
                <div className="flex items-center gap-2">
                  <code className="rounded-md border border-border bg-surface-alt px-2 py-1 font-mono text-xs">
                    {unsafeConfigCommand(vaultPath)}
                  </code>
                  <CopyButton text={unsafeConfigCommand(vaultPath)} />
                </div>
              )}
            </>
          )}
        </div>
      )}
      {status.remotes.length === 0 && <p className="text-muted">{t('settings.gitNoRemote')}</p>}
      {status.remotes.length > 0 && command !== null && vaultPath !== null && (
        <div className="flex flex-col gap-1">
          <p>{t('settings.gitPushHint')}</p>
          <div className="flex items-center gap-2">
            <code className="rounded-md border border-border bg-surface-alt px-2 py-1 font-mono text-xs">
              {command}
            </code>
            <CopyButton text={command} />
          </div>
          {!isAbsolutePathValue(vaultPath) && <p className="text-xs text-muted">{t('settings.gitPushRelative')}</p>}
        </div>
      )}
    </section>
  )
}
