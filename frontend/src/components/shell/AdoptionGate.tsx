import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FolderOpen } from 'lucide-react'
import { useState } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { getVaultAdoption, postVaultAdoption } from '@/api/system'
import type { AdoptionPreview, ProfileInfo } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass } from '@/components/common/styles'
import { localize, useLanguage, useT } from '@/i18n'

/** 02 8.3: `dirty_paths` holds the first 200 paths. */
const DIRTY_PATHS_SHOWN = 200

function stringList(value: unknown): string[] | null {
  return Array.isArray(value) && value.every((item) => typeof item === 'string') ? value : null
}

/**
 * The repository-local Git settings that make adoption unsafe: `details.keys` of 409
 * adoption_unsafe_git_config (GET or POST /api/vault/adoption), or null for any other outcome.
 */
export function unsafeConfigKeysOf(error: unknown): string[] | null {
  if (!isApiError(error) || error.code !== 'adoption_unsafe_git_config') return null
  return stringList(error.details?.keys) ?? []
}

/** The paths that block adoption: the GET preview's dirty_paths or a 409's details.paths. */
export function dirtyPathsOf(preview: AdoptionPreview | undefined, error: unknown): string[] {
  if (isApiError(error) && error.code === 'adoption_dirty_worktree') return stringList(error.details?.paths) ?? []
  return preview?.dirty_paths ?? []
}

function previewValue(value: unknown): string {
  if (value === null || value === undefined || (Array.isArray(value) && value.length === 0)) return '—'
  if (Array.isArray(value)) {
    return value
      .map((item) => (typeof item === 'object' && item !== null ? JSON.stringify(item) : String(item)))
      .join(', ')
  }
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function defaultProfile(profiles: readonly ProfileInfo[]): string | null {
  return (
    (profiles.find((profile) => profile.valid && profile.source === 'builtin') ?? profiles.find((p) => p.valid))?.id ??
    null
  )
}

/**
 * Shown instead of the routes while status.vault is adoption_required (06 2.4):
 * the preview of GET /api/vault/adoption, a profile choice and the confirmation
 * that POSTs. A dirty Git working tree lists its paths and disables confirming.
 */
export function AdoptionGate() {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const adoption = useQuery({ queryKey: keys.vaultAdoption(), queryFn: ({ signal }) => getVaultAdoption(signal) })
  const [chosen, setChosen] = useState<string | null>(null)
  const adopt = useMutation({
    mutationFn: (profileId: string) => postVaultAdoption(profileId),
    onSuccess: (status) => {
      client.setQueryData(keys.status(), status)
      void client.invalidateQueries()
    },
  })

  if (adoption.isPending) {
    return (
      <main className="flex h-full items-center justify-center text-sm text-muted" aria-busy="true">
        {t('common.loading')}
      </main>
    )
  }
  if (adoption.isError) {
    const unsafeKeys = unsafeConfigKeysOf(adoption.error)
    return (
      <main className="mx-auto flex max-w-2xl flex-col gap-4 p-8">
        {unsafeKeys === null ? (
          <ErrorPanel error={adoption.error} onRetry={() => void adoption.refetch()} />
        ) : (
          <>
            <h1 className="flex items-center gap-2 text-xl font-semibold">
              <FolderOpen size={20} aria-hidden="true" />
              {t('adoption.title')}
            </h1>
            <UnsafeConfigPanel keys={unsafeKeys} onRetry={() => void adoption.refetch()} />
          </>
        )}
      </main>
    )
  }

  const { preview, profiles } = adoption.data
  const profileId = chosen ?? defaultProfile(profiles)
  const dirtyPaths = dirtyPathsOf(preview, adopt.error)
  const entries = Object.entries(preview).filter(([key]) => key !== 'dirty_paths')
  const unsafeKeys = unsafeConfigKeysOf(adopt.error)
  const notAdoptable = dirtyPaths.length > 0 || !preview.adoptable
  const blocked = notAdoptable || unsafeKeys !== null
  const otherError =
    adopt.isError && unsafeKeys === null && !(isApiError(adopt.error) && adopt.error.code === 'adoption_dirty_worktree')

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 p-8">
      <header className="flex flex-col gap-2">
        <h1 className="flex items-center gap-2 text-xl font-semibold">
          <FolderOpen size={20} aria-hidden="true" />
          {t('adoption.title')}
        </h1>
        <p className="text-sm text-muted">{t('adoption.description')}</p>
      </header>

      <section aria-labelledby="adoption-preview" className="rounded-lg border border-border">
        <h2 id="adoption-preview" className="border-b border-border px-4 py-2 text-sm font-medium">
          {t('adoption.preview')}
        </h2>
        <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1 px-4 py-3 text-sm">
          {entries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="font-mono text-xs leading-5 text-muted">{key}</dt>
              <dd className="min-w-0 break-words">{previewValue(value)}</dd>
            </div>
          ))}
        </dl>
      </section>

      {unsafeKeys !== null && (
        <UnsafeConfigPanel
          keys={unsafeKeys}
          onRetry={() => {
            adopt.reset()
            void adoption.refetch()
          }}
        />
      )}

      {notAdoptable && (
        <section role="alert" className="rounded-lg border border-critical/40 bg-critical/5 px-4 py-3">
          <h2 className="text-sm font-medium text-critical">
            {dirtyPaths.length > 0 ? t('adoption.dirtyTitle') : t('adoption.notAdoptableTitle')}
          </h2>
          {dirtyPaths.length > 0 && (
            <>
              <p className="mt-1 text-sm">{t('adoption.dirtyHint')}</p>
              <ul aria-label={t('adoption.dirtyTitle')} className="mt-2 max-h-64 overflow-auto font-mono text-xs">
                {dirtyPaths.map((path) => (
                  <li key={path} className="py-0.5">
                    {path}
                  </li>
                ))}
              </ul>
            </>
          )}
          {dirtyPaths.length >= DIRTY_PATHS_SHOWN && (
            <p className="mt-1 text-xs text-muted">{t('adoption.dirtyMore', { count: DIRTY_PATHS_SHOWN })}</p>
          )}
        </section>
      )}

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-sm font-medium">{t('adoption.profile')}</legend>
        {profiles.length === 0 && <p className="text-sm text-muted">{t('adoption.noProfiles')}</p>}
        {profiles.map((profile) => (
          <label
            key={profile.id}
            className={`flex items-start gap-2 rounded-md border border-border px-3 py-2 text-sm ${
              profile.valid ? 'cursor-pointer hover:bg-surface-alt' : 'opacity-60'
            }`}
          >
            <input
              type="radio"
              name="adoption-profile"
              value={profile.id}
              checked={profileId === profile.id}
              disabled={!profile.valid}
              onChange={() => setChosen(profile.id)}
              className="mt-1 accent-accent"
            />
            <span className="flex flex-col">
              <span className="font-medium">{localize(profile.name, language)}</span>
              <span className="font-mono text-xs text-muted">{profile.id}</span>
              {profile.description !== null && (
                <span className="text-xs text-muted">{localize(profile.description, language)}</span>
              )}
              {!profile.valid && <span className="text-xs text-critical">{t('adoption.invalidProfile')}</span>}
            </span>
          </label>
        ))}
      </fieldset>

      {otherError && <ErrorPanel error={adopt.error} />}

      <div className="flex justify-end">
        <button
          type="button"
          className={buttonClass.primary}
          disabled={blocked || profileId === null || adopt.isPending}
          onClick={() => {
            if (profileId !== null) adopt.mutate(profileId)
          }}
        >
          {adopt.isPending ? t('adoption.confirming') : t('adoption.confirm')}
        </button>
      </div>
    </main>
  )
}

/** 409 adoption_unsafe_git_config: the repository's own settings that would make Git run commands. */
function UnsafeConfigPanel({ keys: configKeys, onRetry }: { keys: readonly string[]; onRetry: () => void }) {
  const t = useT()
  return (
    <section role="alert" className="rounded-lg border border-critical/40 bg-critical/5 px-4 py-3">
      <h2 className="text-sm font-medium text-critical">{t('adoption.unsafeTitle')}</h2>
      <p className="mt-1 text-sm">{t('adoption.unsafeHint')}</p>
      <ul aria-label={t('adoption.unsafeTitle')} className="mt-2 max-h-64 overflow-auto font-mono text-xs">
        {configKeys.map((key) => (
          <li key={key} className="py-0.5">
            {key}
          </li>
        ))}
      </ul>
      <div className="mt-2 flex justify-end">
        <button type="button" className={buttonClass.secondary} onClick={onRetry}>
          {t('common.retry')}
        </button>
      </div>
    </section>
  )
}
