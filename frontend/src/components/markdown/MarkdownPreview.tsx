// The Markdown preview (06 3). Notes, clip previews and canvas text use
// variant="note"; assistant answers use variant="model". The pipeline sanitises
// before it decorates (pipeline.ts) and nothing is injected as an HTML string.
// Screens load this module with React.lazy (06 2.1).

import { useCallback, useDeferredValue, useEffect, useMemo, useRef } from 'react'
import Markdown from 'react-markdown'
import { scrollToHeading, type ScrollTarget } from '@/components/markdown/headings'
import { previewPipeline } from '@/components/markdown/pipeline'
import { PREVIEW_COMPONENTS, PreviewContext, type PreviewContextValue } from '@/components/markdown/previewComponents'
import type { PreviewVariant } from '@/components/markdown/rehypeWikilinks'
import { openFence } from '@/lib/streaming'
import { openNoteByName } from '@/nav'

export interface MarkdownPreviewProps {
  /** The whole file or only the body; a leading YAML block is not drawn. */
  source: string
  variant: PreviewVariant
  /** A model answer still arriving (06 3.5). */
  streaming?: boolean
  className?: string
  /** A wikilink or `.md` link was clicked. Default: nav.ts openNoteByName(target, undefined, subpath), without `from`. */
  onOpenNote?: (target: string, subpath: string | null) => void
  /** undefined means not known yet. */
  noteExists?: (target: string) => boolean | undefined
  /** Scroll to this heading once the text is drawn; each `key` scrolls at most once (06 3.2). */
  scrollTarget?: ScrollTarget | null
}

const MERMAID = 'mermaid'

export function MarkdownPreview({
  source,
  variant,
  streaming = false,
  className,
  onOpenNote,
  noteExists,
  scrollTarget,
}: MarkdownPreviewProps) {
  const text = useDeferredValue(source)
  const rootRef = useRef<HTMLDivElement>(null)

  // `[[Note#Heading]]` from another note: scroll once the note's text is on screen. A request whose
  // heading does not exist is dropped after the first non-empty text, so later typing never jumps.
  const scrolledKey = useRef<string | null>(null)
  useEffect(() => {
    if (!scrollTarget || scrolledKey.current === scrollTarget.key) return
    const found = scrollToHeading(rootRef.current, scrollTarget.heading)
    if (found || text.trim() !== '') scrolledKey.current = scrollTarget.key
  }, [scrollTarget, text])

  const pipeline = useMemo(() => previewPipeline({ variant, noteExists, streaming }), [variant, noteExists, streaming])

  const openLink = useCallback(
    (target: string, subpath: string | null): void => {
      // `[[#Heading]]` points into the note on screen.
      if (target === '') {
        if (subpath !== null && !subpath.startsWith('^')) scrollToHeading(rootRef.current, subpath)
        return
      }
      if (onOpenNote) onOpenNote(target, subpath)
      else void openNoteByName(target, undefined, subpath)
    },
    [onOpenNote],
  )

  const pendingMermaid = streaming && openFence(text)?.lang === MERMAID
  const context = useMemo<PreviewContextValue>(
    () => ({ variant, source: text, pendingMermaid, openLink }),
    [variant, text, pendingMermaid, openLink],
  )

  const rootClass = ['markdown-preview prose max-w-none', className].filter(Boolean).join(' ')
  return (
    <div ref={rootRef} className={rootClass} data-variant={variant}>
      <PreviewContext value={context}>
        <Markdown {...pipeline} components={PREVIEW_COMPONENTS}>
          {text}
        </Markdown>
      </PreviewContext>
    </div>
  )
}

export default MarkdownPreview
