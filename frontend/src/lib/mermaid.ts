// The only module that imports pele (06 4, enforced by ESLint). It uses the full
// `pele` entry, so all 33 diagram types render without register(). Only
// components/markdown/PeleMermaid imports this module, and MarkdownPreview loads
// that component with React.lazy, so pele stays out of the entry chunk.

import { mount, PeleError, render } from 'pele'
import type { MountOptions, Mounted, ZoomOptions } from 'pele'

export type { Mounted } from 'pele'

/** Accessible names of pele's zoom buttons; English by default, so the app passes its own. */
export type ZoomLabels = NonNullable<ZoomOptions['labels']>

export type MermaidCode = 'unsupported-diagram' | 'syntax' | 'semantic' | 'limit' | 'internal'

/** line and column are 1-based; 0 and '' when the error has no position. The message contains diagram text. */
export type MermaidFailure = { code: MermaidCode; message: string; line: number; column: number; snippet: string }

export type MermaidRender = { ok: true; svg: string; type: string } | { ok: false; failure: MermaidFailure }

export type MermaidHooks = { onResult(failure: MermaidFailure | null): void; zoomLabels: ZoomLabels }

/**
 * Options of every diagram (D-24). Diagram text is untrusted (notes, clipped pages,
 * model answers): no remote images, three link schemes. Never built from the
 * diagram text, a note or a profile.
 */
export const MERMAID_OPTIONS = Object.freeze({
  images: false,
  linkSchemes: Object.freeze(['http', 'https', 'mailto'] as const),
  linkRel: 'noopener noreferrer',
})

function renderOptions(): MountOptions {
  return { ...MERMAID_OPTIONS, linkSchemes: [...MERMAID_OPTIONS.linkSchemes] }
}

export function describeMermaidError(error: unknown): MermaidFailure {
  if (error instanceof PeleError) {
    return { code: error.code, message: error.message, line: error.line, column: error.column, snippet: error.snippet }
  }
  const message = error instanceof Error ? error.message : String(error)
  return { code: 'internal', message, line: 0, column: 0, snippet: '' }
}

/** Synchronous and DOM-free; never throws. For tests and anything without layout. */
export function renderMermaid(source: string): MermaidRender {
  try {
    const result = render(source, renderOptions())
    return { ok: true, svg: result.svg, type: result.type }
  } catch (error) {
    return { ok: false, failure: describeMermaidError(error) }
  }
}

/**
 * The options mount() and Mounted.update() take. pele recreates its zoom bar when
 * the `zoom` object changes, so build this once per label set and reuse it.
 */
export function mermaidMountOptions(hooks: MermaidHooks): MountOptions {
  return {
    ...renderOptions(),
    zoom: { labels: hooks.zoomLabels },
    onRender: () => hooks.onResult(null),
    onError: (error) => hooks.onResult(describeMermaidError(error)),
  }
}

/**
 * Draws a diagram into `host` with pele's mount(): synchronous, re-laid out on
 * resize, and on an error it keeps the last good drawing dimmed with a `.pele-error`
 * line. The host belongs to pele afterwards. Call update() for new text and
 * destroy() on unmount.
 */
export function mountMermaid(host: HTMLElement, source: string, hooks: MermaidHooks): Mounted {
  return mount(host, source, mermaidMountOptions(hooks))
}
