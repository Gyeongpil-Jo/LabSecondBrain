// "Save as new .canvas" (06 8.2): POST /api/canvas/export-lineage with every node's box.

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { exportLineageCanvas } from '@/api/canvas'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import type { Box, LineageFilter } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { buttonClass, inputClass } from '@/components/common/styles'
import { exportPath } from '@/components/lineage/filter'
import { useT } from '@/i18n'
import { pushNotice } from '@/lib/store'
import { canvasUrl, navigateTo } from '@/nav'

export type ExportCanvasDialogProps = {
  open: boolean
  onClose: () => void
  filter: LineageFilter
  /** Called when the dialog sends, so the boxes are the ones on screen at that moment. */
  positions: () => Record<string, Box>
}

export function ExportCanvasDialog({ open, onClose, filter, positions }: ExportCanvasDialogProps) {
  const t = useT()
  const client = useQueryClient()
  const inputId = useId()
  const hintId = useId()
  const [path, setPath] = useState('')
  const exporting = useMutation({
    mutationFn: () => exportLineageCanvas({ path: exportPath(path), filter, positions: positions() }),
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: keys.canvasList() })
      pushNotice('success', t('lineage.exportSaved', { path: result.path }))
      setPath('')
      onClose()
      navigateTo(canvasUrl(result.path))
    },
  })
  const exists = isApiError(exporting.error) && exporting.error.code === 'note_exists'
  const existingPath =
    isApiError(exporting.error) && typeof exporting.error.details?.path === 'string'
      ? exporting.error.details.path
      : (exportPath(path) ?? '')
  const close = (): void => {
    exporting.reset()
    onClose()
  }

  return (
    <Dialog
      open={open}
      onClose={close}
      title={t('lineage.exportTitle')}
      description={t('lineage.exportDescription')}
      footer={
        <>
          <button type="button" className={buttonClass.secondary} onClick={close}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={buttonClass.primary}
            disabled={exporting.isPending}
            onClick={() => exporting.mutate()}
          >
            {t('lineage.exportConfirm')}
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-2">
        <label htmlFor={inputId} className="text-sm font-medium text-fg">
          {t('lineage.exportPath')}
        </label>
        <input
          id={inputId}
          className={inputClass}
          value={path}
          aria-describedby={hintId}
          aria-invalid={exists}
          onChange={(event) => {
            setPath(event.target.value)
            if (exists) exporting.reset()
          }}
        />
        <p id={hintId} className="text-xs text-muted">
          {t('lineage.exportPathHint')}
        </p>
        {exists && (
          <p role="alert" className="text-sm text-critical">
            {t('lineage.exportExists', { path: existingPath })}
          </p>
        )}
        {exporting.isError && !exists && <ErrorPanel error={exporting.error} />}
      </div>
    </Dialog>
  )
}
