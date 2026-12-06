// The Markdown preview (06 3). Notes, clip previews and canvas text use
// variant="note"; assistant answers use variant="model". The pipeline sanitises
// before it decorates (pipeline.ts) and nothing is injected as an HTML string.
// Screens load this module with React.lazy (06 2.1).

import { useCallback, useDeferredValue, useMemo, useRef } from 'react'
import Markdown from 'react-markdown'
import { scrollToHeading } from '@/components/markdown/headings'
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
  /** A wikilink or `.md` link was clicked. Default: nav.ts openNoteByName(target) without `from`. */
  onOpenNote?: (target: string, subpath: string | null) => void
  /** undefined means not known yet. */
  noteExists?: (target: string) => boolean | undefined
}

const MERMAID = 'mermaid'

export function MarkdownPreview({
  source,
  variant,
  streaming = false,
  className,
  onOpenNote,
  noteExists,
}: MarkdownPreviewProps) {
  const text = useDeferredValue(source)
  const rootRef = useRef<HTMLDivElement>(null)

  const pipeline = useMemo(() => previewPipeline({ variant, noteExists, streaming }), [variant, noteExists, streaming])

  const openLink = useCallback(
    (target: string, subpath: string | null): void => {
      // `[[#Heading]]` points into the note on screen.
      if (target === '') {
        if (subpath !== null && !subpath.startsWith('^')) scrollToHeading(rootRef.current, subpath)
        return
      }
      if (onOpenNote) onOpenNote(target, subpath)
      else void openNoteByName(target)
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
