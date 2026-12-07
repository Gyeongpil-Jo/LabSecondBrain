import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, Copy, FolderOpen, RefreshCw, TriangleExclamationPoint } from 'lucide-react'
import { useState } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { cloneProfile, listProfiles, reloadProfiles, setActiveProfile, trustPlugins } from '@/api/profiles'
import type { CloneProfileRequest, PluginFile, ProfileInfo, ProfileList } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass } from '@/components/common/styles'
import { PluginTrustDialog, pluginFilesOf } from '@/components/settings/PluginTrustDialog'
import { ProfileErrors } from '@/components/settings/ProfileErrors'
import { ProfileFiles } from '@/components/settings/ProfileFiles'
import { errorMessage, localize, translate, useLanguage, useT, type PlainMessageKey } from '@/i18n'
import { pushNotice } from '@/lib/store'

const TRUST_KEYS: Readonly<Record<ProfileInfo['trust'], PlainMessageKey>> = {
  not_required: 'settings.trustNotRequired',
  confirmed: 'settings.trustConfirmed',
  required: 'settings.trustRequired',
}

type TrustState = { profile: ProfileInfo; files: PluginFile[]; changed: boolean }

export type ProfilesTabProps = {
  /** The `profile` URL parameter: whose files are open. */
  selected: string | null
  onSelect: (id: string | null) => void
}

/** 06 6.8 profiles tab: cards, activation with plugin trust, clone, reload, and the file editor. */
export function ProfilesTab({ selected, onSelect }: ProfilesTabProps) {
  const t = useT()
  const language = useLanguage()
  const client = useQueryClient()
  const profiles = useQuery({ queryKey: keys.profiles(), queryFn: ({ signal }) => listProfiles(signal) })
  const [confirming, setConfirming] = useState<ProfileInfo | null>(null)
  const [trust, setTrust] = useState<TrustState | null>(null)
  const [cloning, setCloning] = useState<ProfileInfo | null>(null)

  const afterProfileChange = (): void => {
    for (const area of ['profiles', 'templates', 'tables', 'lineage', 'measurements', 'audit'] as const) {
      void client.invalidateQueries({ queryKey: [area] })
    }
  }

  const activate = useMutation({
    mutationFn: (profile: ProfileInfo) => setActiveProfile(profile.id),
    onSuccess: (result, profile) => {
      client.setQueryData(keys.status(), result.status)
      afterProfileChange()
      setConfirming(null)
      setTrust(null)
      pushNotice('success', translate(language, 'settings.activated', { name: localize(profile.name, language) }))
    },
    onError: (error, profile) => {
      if (isApiError(error) && error.code === 'plugin_trust_required') {
        setConfirming(null)
        setTrust({ profile, files: pluginFilesOf(error.details), changed: false })
      }
    },
  })

  const confirmTrust = useMutation({
    mutationFn: (state: TrustState) => trustPlugins(state.profile.id, state.files),
    onSuccess: (_result, state) => activate.mutate(state.profile),
    onError: (error, state) => {
      if (isApiError(error) && error.code === 'plugin_files_changed') {
        setTrust({ profile: state.profile, files: pluginFilesOf(error.details), changed: true })
      }
    },
  })

  const reload = useMutation({
    mutationFn: reloadProfiles,
    onSuccess: (list: ProfileList) => {
      client.setQueryData(keys.profiles(), list)
      afterProfileChange()
      pushNotice('success', translate(language, 'settings.reloaded'))
    },
    onError: (error) => pushNotice('critical', errorMessage(language, error)),
  })

  const items = profiles.data?.items ?? []
  const open = items.find((profile) => profile.id === selected) ?? null
  const trustError =
    confirmTrust.isError && !(isApiError(confirmTrust.error) && confirmTrust.error.code === 'plugin_files_changed')
      ? confirmTrust.error
      : activate.isError &&
          trust !== null &&
          !(isApiError(activate.error) && activate.error.code === 'plugin_trust_required')
        ? activate.error
        : null

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={reload.isPending}
          onClick={() => reload.mutate()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          {t('settings.reload')}
        </button>
        <span className="text-xs text-muted">{t('settings.reloadHint')}</span>
      </div>
      {profiles.isPending && <p className="text-sm text-muted">{t('common.loading')}</p>}
      {profiles.isError && <ErrorPanel error={profiles.error} onRetry={() => void profiles.refetch()} />}
      {profiles.isSuccess && items.length === 0 && <EmptyState title={t('settings.noProfiles')} />}
      <ul className="grid gap-3 lg:grid-cols-2">
        {items.map((profile) => (
          <ProfileCard
            key={profile.id}
            profile={profile}
            onActivate={() => {
              activate.reset()
              setConfirming(profile)
            }}
            onClone={() => setCloning(profile)}
            onFiles={() => onSelect(profile.id)}
            filesOpen={profile.id === selected}
          />
        ))}
      </ul>

      {open !== null && (
        <section
          aria-label={t('settings.filesTitle', { name: localize(open.name, language) })}
          className="flex flex-col gap-2"
        >
          <div className="flex items-center gap-2">
            <h3 className="mr-auto text-base font-semibold">
              {t('settings.filesTitle', { name: localize(open.name, language) })}
            </h3>
            <button type="button" className={buttonClass.ghost} onClick={() => onSelect(null)}>
              {t('settings.closeFiles')}
            </button>
          </div>
          <ProfileFiles key={open.id} profile={open} />
        </section>
      )}

      {confirming !== null && (
        <Dialog
          open
          onClose={() => setConfirming(null)}
          title={t('settings.activateTitle', { name: localize(confirming.name, language) })}
          size="sm"
          footer={
            <>
              <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(null)}>
                {t('common.cancel')}
              </button>
              <button
                type="button"
                className={buttonClass.primary}
                disabled={activate.isPending}
                onClick={() => activate.mutate(confirming)}
              >
                {activate.isPending ? t('settings.activating') : t('settings.activate')}
              </button>
            </>
          }
        >
          <p className="text-sm">{t('settings.activateBody')}</p>
          {activate.isError && <ErrorPanel className="mt-3" error={activate.error} />}
        </Dialog>
      )}

      {trust !== null && (
        <PluginTrustDialog
          name={localize(trust.profile.name, language)}
          files={trust.files}
          changed={trust.changed}
          busy={confirmTrust.isPending || activate.isPending}
          error={trustError}
          onConfirm={() => confirmTrust.mutate(trust)}
          onCancel={() => {
            setTrust(null)
            confirmTrust.reset()
            activate.reset()
          }}
        />
      )}

      {cloning !== null && (
        <CloneDialog
          source={cloning}
          onClose={() => setCloning(null)}
          onCloned={(created) => {
            setCloning(null)
            void client.invalidateQueries({ queryKey: keys.profiles() })
            pushNotice('success', translate(language, 'settings.cloned', { id: created.id }))
            onSelect(created.id)
          }}
        />
      )}
    </div>
  )
}

function ProfileCard({
  profile,
  onActivate,
  onClone,
  onFiles,
  filesOpen,
}: {
  profile: ProfileInfo
  onActivate: () => void
  onClone: () => void
  onFiles: () => void
  filesOpen: boolean
}) {
  const t = useT()
  const language = useLanguage()
  const description = localize(profile.description, language)
  return (
    <li
      className={`flex flex-col gap-2 rounded-lg border p-4 text-sm ${profile.active ? 'border-accent' : 'border-border'}`}
      data-profile={profile.id}
      aria-label={localize(profile.name, language)}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{localize(profile.name, language)}</span>
        <span className="font-mono text-xs text-muted">{profile.id}</span>
        {profile.active && (
          <span className="rounded bg-accent px-1.5 text-xs text-accent-fg">{t('settings.active')}</span>
        )}
        <span className="rounded border border-border px-1.5 text-xs">
          {profile.source === 'builtin' ? t('settings.builtin') : t('settings.user')}
        </span>
      </div>
      {description !== '' && <p className="text-muted">{description}</p>}
      {profile.cloned_from !== null && (
        <p className="text-xs text-muted">{t('settings.clonedFrom', { id: profile.cloned_from })}</p>
      )}
      <div className="flex flex-wrap items-center gap-3 text-xs">
        {profile.valid ? (
          <span className="inline-flex items-center gap-1 text-success">
            <CircleCheck size={12} aria-hidden="true" />
            {t('settings.valid')}
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 text-critical">
            <TriangleExclamationPoint size={12} aria-hidden="true" />
            {t('settings.invalid')}
          </span>
        )}
        <span className={profile.trust === 'required' ? 'text-warning' : 'text-muted'}>
          {t(TRUST_KEYS[profile.trust])}
        </span>
      </div>
      {profile.errors.length > 0 && <ProfileErrors errors={profile.errors} />}
      <div className="mt-1 flex flex-wrap gap-2">
        {!profile.active && (
          <button
            type="button"
            className={buttonClass.secondary}
            disabled={!profile.valid}
            title={profile.valid ? undefined : t('settings.invalid')}
            onClick={onActivate}
          >
            {t('settings.activate')}
          </button>
        )}
        <button type="button" className={buttonClass.ghost} onClick={onClone}>
          <Copy size={14} aria-hidden="true" />
          {t('settings.clone')}
        </button>
        <button type="button" className={buttonClass.ghost} aria-pressed={filesOpen} onClick={onFiles}>
          <FolderOpen size={14} aria-hidden="true" />
          {t('settings.files')}
        </button>
      </div>
    </li>
  )
}

function CloneDialog({
  source,
  onClose,
  onCloned,
}: {
  source: ProfileInfo
  onClose: () => void
  onCloned: (created: ProfileInfo) => void
}) {
  const t = useT()
  const language = useLanguage()
  const [newId, setNewId] = useState('')
  const [nameKo, setNameKo] = useState('')
  const [nameEn, setNameEn] = useState('')
  const clone = useMutation({
    mutationFn: (request: CloneProfileRequest) => cloneProfile(source.id, request),
    onSuccess: onCloned,
  })
  const submit = (): void => {
    const request: CloneProfileRequest = { new_id: newId.trim() }
    if (nameKo.trim() !== '' || nameEn.trim() !== '') {
      request.name = { ko: nameKo.trim() || nameEn.trim(), en: nameEn.trim() || nameKo.trim() }
    }
    clone.mutate(request)
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('settings.cloneTitle', { name: localize(source.name, language) })}
      size="sm"
      footer={
        <>
          <button type="button" className={buttonClass.secondary} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={newId.trim() === '' || clone.isPending}
            onClick={submit}
          >
            {t('settings.cloneConfirm')}
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-3 text-sm">
        <div className="flex flex-col gap-1">
          <label htmlFor="settings-clone-id">{t('settings.cloneId')}</label>
          <input
            id="settings-clone-id"
            className={inputClass}
            value={newId}
            aria-describedby="settings-clone-id-hint"
            onChange={(event) => setNewId(event.target.value)}
          />
          <span id="settings-clone-id-hint" className="text-xs text-muted">
            {t('settings.cloneIdHint')}
          </span>
        </div>
        <label className="flex flex-col gap-1">
          {t('settings.cloneNameKo')}
          <input className={inputClass} value={nameKo} onChange={(event) => setNameKo(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1">
          {t('settings.cloneNameEn')}
          <input className={inputClass} value={nameEn} onChange={(event) => setNameEn(event.target.value)} />
        </label>
        {clone.isError && <ErrorPanel error={clone.error} />}
      </div>
    </Dialog>
  )
}
