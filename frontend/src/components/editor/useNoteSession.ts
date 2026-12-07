// One open note (06 5.4): {path, baseSha256, baseText, text}. The server's
// NoteDoc lives in the query cache; a draft exists only while the text differs
// from it, so a clean buffer simply follows the cache and reloads by itself
// when vault.changed refetches the note.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { isApiError } from '@/api/client'
import { keys } from '@/api/keys'
import { createNote, getNote, saveNote, trashNote } from '@/api/notes'
import type { NoteDoc, SaveResult } from '@/api/types'
import type { DiskVersion } from '@/components/editor/ConflictDialog'
import { setEditorCompare } from '@/components/editor/compare'
import { isOwnWrite, rememberOwnWrite } from '@/components/editor/ownWrites'
import { translate, useLanguage } from '@/i18n'
import { pushNotice } from '@/lib/store'

export type Draft = { baseSha256: string; baseText: string; text: string }
export type ConflictState = { mode: 'conflict' | 'external'; current: DiskVersion | null }

/** `details.current` of a 409 write_conflict: `{sha256, text}` or null when the file is gone. */
export function conflictCurrent(details: Record<string, unknown> | null): DiskVersion | null {
  const current = details?.current
  if (typeof current !== 'object' || current === null) return null
  const { sha256, text } = current as Record<string, unknown>
  return typeof sha256 === 'string' && typeof text === 'string' ? { sha256, text } : null
}

function withSave(doc: NoteDoc | undefined, result: SaveResult, text: string): NoteDoc | undefined {
  if (doc === undefined) return doc
  return {
    ...doc,
    sha256: result.sha256,
    mtime: result.mtime,
    fm_state: result.fm_state,
    fm_error: result.fm_error,
    text,
  }
}

export function useNoteSession(path: string) {
  const client = useQueryClient()
  const language = useLanguage()
  const fileKey = keys.noteFile(path)
  const query = useQuery({ queryKey: fileKey, queryFn: ({ signal }) => getNote(path, signal) })
  const doc = query.data
  const [draft, setDraft] = useState<Draft | null>(null)
  const [conflict, setConflict] = useState<ConflictState | null>(null)
  const [saveError, setSaveError] = useState<unknown>(null)

  const diskText = doc?.text ?? ''
  const text = draft?.text ?? diskText
  const baseSha256 = draft?.baseSha256 ?? doc?.sha256 ?? ''
  const dirty = draft !== null && draft.text !== draft.baseText
  const externalChange = draft !== null && doc !== undefined && doc.sha256 !== draft.baseSha256
  const missing = isApiError(query.error) && query.error.code === 'path_not_found'
  const removed = missing && doc !== undefined

  // "디스크에서 갱신됨" for a clean buffer that followed a change made elsewhere (06 5.4 step 5).
  const lastSha = useRef<string | null>(null)
  const sha = doc?.sha256 ?? null
  useEffect(() => {
    if (sha === null) return
    const previous = lastSha.current
    lastSha.current = sha
    if (previous !== null && previous !== sha && draft === null && !isOwnWrite(path, sha)) {
      pushNotice('info', translate(language, 'editor.reloaded'))
    }
  }, [sha, draft, path, language])

  const edit = (value: string): void => {
    setDraft((previous) => {
      const base: Draft | null =
        previous ?? (doc === undefined ? null : { baseSha256: doc.sha256, baseText: diskText, text: value })
      if (base === null) return previous
      const next = { ...base, text: value }
      // Typing back to the disk text makes the buffer clean again.
      if (next.text === next.baseText && doc !== undefined && next.baseSha256 === doc.sha256) return null
      return next
    })
  }

  const afterWrite = (result: SaveResult, sent: string): void => {
    rememberOwnWrite(path, result.sha256)
    client.setQueryData<NoteDoc>(fileKey, (old) => withSave(old, result, sent))
    setDraft((previous) =>
      previous === null || previous.text === sent
        ? null
        : { baseSha256: result.sha256, baseText: sent, text: previous.text },
    )
    setSaveError(null)
    setConflict(null)
    // vault.changed skips own writes (06 2.3): refresh this note's links and properties here.
    void client.invalidateQueries({ queryKey: keys.links(path) })
    void client.invalidateQueries({ queryKey: fileKey })
  }

  const save = useMutation({
    mutationFn: ({ body, ifMatch }: { body: string; ifMatch: string }) => saveNote(path, body, ifMatch),
    onSuccess: (result, { body }) => afterWrite(result, body),
    onError: (error) => {
      if (isApiError(error) && error.code === 'write_conflict') {
        const current = conflictCurrent(error.details)
        if (current !== null) {
          client.setQueryData<NoteDoc>(fileKey, (old) =>
            old === undefined ? old : { ...old, sha256: current.sha256, text: current.text },
          )
          void client.invalidateQueries({ queryKey: fileKey })
        }
        setConflict({ mode: 'conflict', current })
        return
      }
      setSaveError(error)
    },
  })

  const recreate = useMutation({
    mutationFn: (body: string) => createNote({ path, text: body }),
    onSuccess: (result, body) => {
      if (result.filled_keys.length > 0) {
        pushNotice('warning', translate(language, 'editor.filledKeys', { keys: result.filled_keys.join(', ') }))
      }
      afterWrite(result, body)
    },
    onError: (error) => setSaveError(error),
  })

  const trash = useMutation({
    mutationFn: () => trashNote(path, baseSha256),
  })

  return {
    query,
    doc,
    text,
    diskText,
    baseSha256,
    dirty,
    externalChange,
    removed,
    missing,
    conflict,
    saveError,
    saving: save.isPending || recreate.isPending,
    trash,
    edit,
    save: (body: string = text): void => {
      if (doc === undefined) return
      setSaveError(null)
      save.mutate({ body, ifMatch: baseSha256 })
    },
    /** "차이 보기" for a dirty buffer whose file changed on disk. */
    showExternalDiff: (): void => {
      if (doc === undefined) return
      setConflict({ mode: 'external', current: doc.text === null ? null : { sha256: doc.sha256, text: doc.text } })
    },
    closeConflict: (): void => setConflict(null),
    loadDisk: (): void => {
      setDraft(null)
      setConflict(null)
    },
    mergeManually: (): void => {
      const current = conflict?.current
      if (current === null || current === undefined) return
      setDraft((previous) => ({ baseSha256: current.sha256, baseText: current.text, text: previous?.text ?? text }))
      setEditorCompare({ path, kind: 'disk', text: current.text })
      setConflict(null)
    },
    overwrite: (): void => {
      const current = conflict?.current
      if (current === null || current === undefined) return
      setSaveError(null)
      save.mutate({ body: text, ifMatch: current.sha256 })
    },
    recreate: (): void => recreate.mutate(text),
    discard: (): void => {
      setDraft(null)
      setConflict(null)
      void client.resetQueries({ queryKey: fileKey })
    },
  }
}

export type NoteSession = ReturnType<typeof useNoteSession>
