import type { PluginFile } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, toneClass } from '@/components/common/styles'
import { useT } from '@/i18n'
import { settingsTableClass } from '@/components/settings/styles'

/** `details.files` of 409 plugin_trust_required / plugin_files_changed (05 3.12). */
export function pluginFilesOf(details: Record<string, unknown> | null | undefined): PluginFile[] {
  const files = details?.files
  if (!Array.isArray(files)) return []
  return files.flatMap((item: unknown) => {
    if (typeof item !== 'object' || item === null) return []
    const { path, size, sha256 } = item as Record<string, unknown>
    if (typeof path !== 'string' || typeof sha256 !== 'string') return []
    return [{ path, size: typeof size === 'number' ? size : 0, sha256 }]
  })
}

/** Path, size and SHA-256 of each plugin file (01 11). */
export function PluginFileTable({ files }: { files: readonly PluginFile[] }) {
  const t = useT()
  return (
    <table className={`${settingsTableClass} w-full text-sm`}>
      <thead>
        <tr>
          <th scope="col">{t('settings.pluginPath')}</th>
          <th scope="col">{t('settings.pluginSize')}</th>
          <th scope="col">{t('settings.pluginSha')}</th>
        </tr>
      </thead>
      <tbody>
        {files.map((file) => (
          <tr key={file.path}>
            <td className="font-mono text-xs">{file.path}</td>
            <td className="text-xs whitespace-nowrap">{t('settings.bytes', { count: file.size })}</td>
            <td className="font-mono text-xs break-all">{file.sha256}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export type PluginTrustDialogProps = {
  name: string
  files: readonly PluginFile[]
  /** The list changed under the dialog (409 plugin_files_changed). */
  changed: boolean
  busy: boolean
  error: unknown
  onConfirm: () => void
  onCancel: () => void
}

/** 06 6.8: confirming sends exactly the shown list to POST …/trust; cancelling changes nothing. */
export function PluginTrustDialog({ name, files, changed, busy, error, onConfirm, onCancel }: PluginTrustDialogProps) {
  const t = useT()
  return (
    <Dialog
      open
      onClose={onCancel}
      title={t('settings.trustTitle', { name })}
      size="lg"
      closeOnBackdrop={false}
      footer={
        <>
          <button type="button" className={buttonClass.secondary} onClick={onCancel}>
            {t('common.cancel')}
          </button>
          <button type="button" className={buttonClass.primary} disabled={busy} onClick={onConfirm}>
            {t('settings.trustConfirm')}
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-3">
        <p className="text-sm">{t('settings.trustBody')}</p>
        {changed && (
          <p className={`rounded-md border px-3 py-2 text-sm ${toneClass.warning}`} role="alert">
            {t('settings.trustChanged')}
          </p>
        )}
        <PluginFileTable files={files} />
        {error !== null && error !== undefined && <ErrorPanel error={error} />}
      </div>
    </Dialog>
  )
}
