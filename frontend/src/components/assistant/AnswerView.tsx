import { useQueries } from '@tanstack/react-query'
import { Suspense, useCallback, useMemo } from 'react'
import { keys } from '@/api/keys'
import { resolveLink } from '@/api/notes'
import type { Badge, LinkResolution, StoredBadge } from '@/api/types'
import { CitationBadge } from '@/components/assistant/CitationBadge'
import { MarkdownPreview } from '@/components/assistant/preview'
import { wikilinkTargets } from '@/components/assistant/text'
import { useT } from '@/i18n'
import { badgeKey } from '@/lib/streaming'
import { openNoteByName } from '@/nav'

/** A text segment with its citations: the stored display (04 3.5) and the streamed answer share this shape. */
export type DisplaySegment = { text: string; citations: { cited_text: string; badges: StoredBadge[] }[] }

/**
 * Drops badges already shown earlier in the same answer (06 3.5: note by path,
 * slide by path and number, raw_path by path and field) and citations left
 * without badges. Stored turns are merged the same way as streamed ones.
 */
export function mergeBadges(segments: readonly DisplaySegment[]): DisplaySegment[] {
  const seen = new Set<string>()
  return segments.map((segment) => ({
    text: segment.text,
    citations: segment.citations
      .map((citation) => ({
        cited_text: citation.cited_text,
        badges: citation.badges.filter((badge) => {
          const key = badgeKey(badge)
          if (seen.has(key)) return false
          seen.add(key)
          return true
        }),
      }))
      .filter((citation) => citation.badges.length > 0),
  }))
}

const NO_TARGETS: readonly string[] = []

/** While an answer streams every `[[link]]` stays text (06 3.5). */
function unknownNote(): undefined {
  return undefined
}

/** The resolved path of each target: undefined while unknown, null when broken or ambiguous. */
function resolvedPaths(results: { data?: LinkResolution }[]): (string | null | undefined)[] {
  return results.map((result) => (result.data === undefined ? undefined : result.data.path))
}

export type AnswerViewProps = {
  segments: readonly DisplaySegment[]
  /** The answer is still arriving: wikilinks stay text and the last segment may hold an open fence. */
  streaming: boolean
  onOpenBadge: (badge: Badge) => void
  /** A resolved `[[link]]` in the answer was clicked. */
  onOpenLink: (name: string, path: string) => void
}

/**
 * One answer: each segment drawn as model Markdown (06 3.4) followed by its
 * citation badges. After the answer is complete its distinct `[[targets]]`
 * are resolved and only those with a path become links (06 3.5).
 */
export function AnswerView({ segments, streaming, onOpenBadge, onOpenLink }: AnswerViewProps) {
  const t = useT()
  const merged = useMemo(() => mergeBadges(segments), [segments])
  const targets = useMemo(
    () => (streaming ? NO_TARGETS : [...new Set(segments.flatMap((segment) => wikilinkTargets(segment.text)))]),
    [segments, streaming],
  )
  const paths = useQueries({
    queries: targets.map((target) => ({
      queryKey: keys.noteResolve(target),
      queryFn: ({ signal }: { signal: AbortSignal }) => resolveLink(target, undefined, signal),
    })),
    combine: resolvedPaths,
  })
  // Stable callbacks: the preview rebuilds its pipeline when noteExists changes.
  const resolved = useMemo(() => new Map(targets.map((target, index) => [target, paths[index]])), [targets, paths])
  const noteExists = useCallback(
    (target: string): boolean | undefined => {
      const path = resolved.get(target.trim())
      return path === undefined ? undefined : path !== null
    },
    [resolved],
  )
  const openLink = useCallback(
    (target: string, subpath: string | null): void => {
      const path = resolved.get(target.trim())
      if (path !== null && path !== undefined) onOpenLink(target.trim(), path)
      else void openNoteByName(target, undefined, subpath)
    },
    [resolved, onOpenLink],
  )

  const last = merged.length - 1
  return (
    <div className="assistant-answer flex flex-col gap-3" data-streaming={streaming || undefined}>
      {merged.map((segment, index) => {
        const live = streaming && index === last
        return (
          <div key={index} className="assistant-segment flex flex-col gap-1.5">
            <Suspense fallback={<p className="text-sm whitespace-pre-wrap">{segment.text}</p>}>
              <MarkdownPreview
                source={segment.text}
                variant="model"
                streaming={live}
                noteExists={streaming ? unknownNote : noteExists}
                onOpenNote={openLink}
              />
            </Suspense>
            {segment.citations.length > 0 && (
              <div className="flex flex-wrap gap-1" aria-label={t('assistant.sources')} role="group">
                {segment.citations.flatMap((citation, citationIndex) =>
                  citation.badges.map((badge) => (
                    <CitationBadge
                      key={`${citationIndex}:${badgeKey(badge)}`}
                      badge={badge}
                      citedText={citation.cited_text}
                      onOpen={onOpenBadge}
                    />
                  )),
                )}
              </div>
            )}
          </div>
        )
      })}
      {streaming && <span className="assistant-caret" aria-hidden="true" />}
    </div>
  )
}
