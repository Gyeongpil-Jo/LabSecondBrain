// One ```mermaid block drawn by pele's mount() (06 4). The inner div.pele-host
// belongs to pele: React gives it no children and no style. Loaded lazily by
// MarkdownPreview, so pele (through lib/mermaid.ts) stays in its own chunk.

import { useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { codeMessage, useLanguage, useT } from '@/i18n'
import { mermaidMountOptions, mountMermaid, type MermaidFailure, type Mounted, type ZoomLabels } from '@/lib/mermaid'
import { openNoteByName } from '@/nav'

export interface PeleMermaidProps {
  source: string
  className?: string
  /** A node marked `:::internal-link` was clicked; the argument is a note name, not a URL. */
  onOpenNote?: (noteName: string) => void
  /** An http:, https: or mailto: link in the diagram was clicked. Default: a new window without opener. */
  onOpenExternal?: (href: string) => void
}

const EXTERNAL_HREF = /^(?:https?:|mailto:)/i

function openExternalDefault(href: string): void {
  window.open(href, '_blank', 'noopener,noreferrer')
}

function openNoteDefault(noteName: string): void {
  void openNoteByName(noteName)
}

export function PeleMermaid({ source, className, onOpenNote, onOpenExternal }: PeleMermaidProps) {
  const t = useT()
  const language = useLanguage()
  const hostRef = useRef<HTMLDivElement>(null)
  const mountedRef = useRef<Mounted | null>(null)
  const labelsRef = useRef<ZoomLabels | null>(null)
  const [failure, setFailure] = useState<MermaidFailure | null>(null)

  // A new object only when the language changes: pele rebuilds its zoom bar for a new one.
  const zoomLabels = useMemo<ZoomLabels>(
    () => ({ zoomIn: t('markdown.zoomIn'), zoomOut: t('markdown.zoomOut'), reset: t('markdown.zoomReset') }),
    [t],
  )

  useLayoutEffect(() => {
    const host = hostRef.current
    if (!host) return
    const hooks = { onResult: setFailure, zoomLabels }
    const mounted = mountedRef.current
    if (mounted === null) mountedRef.current = mountMermaid(host, source, hooks)
    else if (labelsRef.current === zoomLabels) mounted.update(source)
    else mounted.update(source, mermaidMountOptions(hooks))
    labelsRef.current = zoomLabels
  }, [source, zoomLabels])

  // Unmount only. Declared after the effect above so that StrictMode's simulated
  // unmount clears the handle and the re-run mounts again.
  useLayoutEffect(
    () => () => {
      mountedRef.current?.destroy()
      mountedRef.current = null
      labelsRef.current = null
    },
    [],
  )

  // Every anchor in the drawing is intercepted: the SPA never follows a diagram URL itself.
  const handleClick = (event: MouseEvent<HTMLDivElement>): void => {
    const anchor = event.target instanceof Element ? event.target.closest('a') : null
    if (!anchor || !event.currentTarget.contains(anchor)) return
    event.preventDefault()
    if (anchor.classList.contains('internal-link')) {
      // data-href is a note name that pele did not filter as a URL: only the resolver sees it.
      const noteName = anchor.getAttribute('data-href')
      if (noteName) (onOpenNote ?? openNoteDefault)(noteName)
      return
    }
    const href = anchor.getAttribute('href') ?? anchor.getAttribute('xlink:href')
    if (href && EXTERNAL_HREF.test(href)) (onOpenExternal ?? openExternalDefault)(href)
  }

  const blockClass = className ? `mermaid-block ${className}` : 'mermaid-block'
  return (
    // The click handler only intercepts links that pele drew (Enter on a focused anchor also fires click).
    <div className={blockClass} data-mermaid-state={failure ? 'error' : 'ok'} onClick={handleClick}>
      <div ref={hostRef} className="pele-host" />
      {failure && (
        <p className="mermaid-error">
          {codeMessage(language, 'mermaid', failure.code)}
          {failure.line > 0 && (
            <span className="mermaid-error-position">
              {' '}
              {failure.column > 0
                ? t('markdown.errorAt', { line: failure.line, column: failure.column })
                : t('markdown.errorAtLine', { line: failure.line })}
            </span>
          )}
        </p>
      )}
      <details className="mermaid-source">
        <summary>{t('markdown.showSource')}</summary>
        <pre>
          <code className="language-mermaid">{source}</code>
        </pre>
      </details>
    </div>
  )
}

export default PeleMermaid
