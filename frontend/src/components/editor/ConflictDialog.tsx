// 06 5.4 steps 2–3: a save answered 409 write_conflict, or the file changed on
// disk while the buffer was dirty. Shows the line diff of disk and buffer.

import { useState } from 'react'
import { Dialog } from '@/components/common/Dialog'
import { DiffView } from '@/components/common/DiffView'
import { buttonClass } from '@/components/common/styles'
import { useT } from '@/i18n'

export type DiskVersion = { sha256: string; text: string }

export type ConflictDialogProps = {
  open: boolean
  /** The disk version from `details.current`; null when the file is gone. */
  current: DiskVersion | null
  /** My buffer. */
  mine: string
  /** `conflict` after a refused save, `external` for "차이 보기" of a changed file. */
  mode?: 'conflict' | 'external'
  busy?: boolean
  onLoadDisk: () => void
  onMerge: () => void
  /** Called after the second confirmation. */
  onOverwrite: () => void
  onRecreate: () => void
  onDiscard: () => void
  onClose: () => void
}

export function ConflictDialog({
  open,
  current,
  mine,
  mode = 'conflict',
  busy = false,
  onLoadDisk,
  onMerge,
  onOverwrite,
  onRecreate,
  onDiscard,
  onClose,
}: ConflictDialogProps) {
  const t = useT()
  const [confirming, setConfirming] = useState(false)
  const close = (): void => {
    setConfirming(false)
    onClose()
  }

  if (current === null) {
    return (
      <Dialog
        open={open}
        onClose={close}
        title={t('editor.goneTitle')}
        description={t('editor.goneDescription')}
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={close}>
              {t('common.close')}
            </button>
            <button type="button" className={buttonClass.danger} disabled={busy} onClick={onDiscard}>
              {t('editor.discard')}
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={onRecreate}>
              {t('editor.recreate')}
            </button>
          </>
        }
      />
    )
  }

  const footer = confirming ? (
    <>
      <p className="mr-auto self-center text-sm text-critical">{t('editor.overwriteConfirm')}</p>
      <button type="button" className={buttonClass.secondary} onClick={() => setConfirming(false)}>
        {t('common.cancel')}
      </button>
      <button
        type="button"
        className={buttonClass.danger}
        disabled={busy}
        onClick={() => {
          setConfirming(false)
          onOverwrite()
        }}
      >
        {t('editor.overwriteYes')}
      </button>
    </>
  ) : (
    <>
      <button type="button" className={buttonClass.ghost} onClick={close}>
        {t('common.close')}
      </button>
      <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onLoadDisk}>
        {t('editor.loadDisk')}
      </button>
      <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onMerge}>
        {t('editor.mergeManually')}
      </button>
      <button type="button" className={buttonClass.danger} disabled={busy} onClick={() => setConfirming(true)}>
        {t('editor.overwrite')}
      </button>
    </>
  )

  return (
    <Dialog
      open={open}
      onClose={close}
      size="xl"
      title={mode === 'conflict' ? t('editor.conflictTitle') : t('editor.externalTitle')}
      description={mode === 'conflict' ? t('editor.conflictDescription') : t('editor.externalDescription')}
      footer={footer}
    >
      <DiffView
        before={current.text}
        after={mine}
        beforeLabel={t('editor.diskLabel')}
        afterLabel={t('editor.mineLabel')}
      />
    </Dialog>
  )
}
