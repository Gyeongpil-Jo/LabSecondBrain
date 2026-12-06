// Knap templates (06 5.1): highlighting is not validation. 800 ms after an
// edit the text goes to POST /api/templates/validate and the 1-based
// line/column diagnostics become document offsets for CodeEditor.

import { useMutation } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { validateTemplate } from '@/api/templates'
import type { KnapDiagnostic } from '@/api/types'
import { useDebouncedValue } from '@/components/common/useDebouncedValue'
import type { EditorDiagnostic } from '@/components/editor/CodeEditor'

export const KNAP_VALIDATE_DELAY_MS = 800

const NONE: EditorDiagnostic[] = []

/** Maps 1-based line/column positions to offsets; a diagnostic marks one character (or the line end). */
export function knapDiagnosticsToEditor(text: string, diagnostics: readonly KnapDiagnostic[]): EditorDiagnostic[] {
  const lines = text.split('\n')
  const starts: number[] = []
  let offset = 0
  for (const line of lines) {
    starts.push(offset)
    offset += line.length + 1
  }
  return diagnostics.map((item) => {
    const index = Math.min(Math.max(item.line, 1), lines.length) - 1
    const lineText = lines[index] ?? ''
    const column = Math.min(Math.max(item.column, 1) - 1, lineText.length)
    const from = (starts[index] ?? 0) + column
    const to = column < lineText.length ? from + 1 : from
    const message = item.code === '' ? item.message : `${item.message} (${item.code})`
    return { from, to, severity: item.severity, message }
  })
}

/** Diagnostics for a template text; `enabled` is false when knap is unavailable (06 2.4). */
export function useKnapDiagnostics(text: string, enabled: boolean): EditorDiagnostic[] {
  const debounced = useDebouncedValue(text, KNAP_VALIDATE_DELAY_MS)
  const { mutate, data, variables } = useMutation({ mutationFn: (source: string) => validateTemplate(source) })
  useEffect(() => {
    if (enabled) mutate(debounced)
  }, [debounced, enabled, mutate])
  return useMemo(
    () =>
      !enabled || data === undefined || variables === undefined
        ? NONE
        : knapDiagnosticsToEditor(variables, data.diagnostics),
    [enabled, data, variables],
  )
}
