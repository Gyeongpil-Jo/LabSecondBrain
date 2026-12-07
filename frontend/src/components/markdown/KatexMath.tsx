// TeX through KaTeX directly (06 3.3, D-24): trust off, errors shown in place.
// Loaded lazily by MarkdownPreview, so KaTeX and its CSS come with the first
// formula. katex.render() builds DOM nodes into the element React leaves empty;
// no HTML string is injected.

import katex from 'katex'
import 'katex/dist/katex.min.css'
import { useLayoutEffect, useState } from 'react'

export interface KatexMathProps {
  tex: string
  display?: boolean
}

export function KatexMath({ tex, display = false }: KatexMathProps) {
  const [element, setElement] = useState<HTMLElement | null>(null)

  useLayoutEffect(() => {
    if (!element) return
    // A broken formula is drawn by KaTeX as its source in the error colour (throwOnError: false).
    katex.render(tex, element, { displayMode: display, throwOnError: false, trust: false })
  }, [element, tex, display])

  return display ? (
    <div ref={setElement} className="math math-display" />
  ) : (
    <span ref={setElement} className="math math-inline" />
  )
}

export default KatexMath
