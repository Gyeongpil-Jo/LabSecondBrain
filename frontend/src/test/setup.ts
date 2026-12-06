import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// test/api.ts (fetch) and test/ws.ts (WebSocket) replace globals through
// vi.stubGlobal; restore the real ones after every test in every environment.
afterEach(() => {
  vi.unstubAllGlobals()
})

// jsdom stubs (06 10.2). Files marked `// @vitest-environment node` have no
// HTMLElement, so every stub is skipped there.

const STUB_OFFSET_WIDTH = 160
const STUB_OFFSET_HEIGHT = 48
const STUB_CLIENT_WIDTH = 800

class ResizeObserverStub implements ResizeObserver {
  private readonly callback: ResizeObserverCallback

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback
  }

  observe(target: Element): void {
    const entry = { target, contentRect: target.getBoundingClientRect() } as ResizeObserverEntry
    this.callback([entry], this)
  }

  unobserve(): void {}

  disconnect(): void {}
}

// Minimal DOMMatrixReadOnly: React Flow reads the zoom level as m22 of the
// viewport transform, so only scale() needs to be parsed.
class DOMMatrixReadOnlyStub {
  readonly m22: number

  constructor(transform?: string) {
    const scale = transform?.match(/scale\(([^)]+)\)/)
    this.m22 = scale?.[1] !== undefined ? Number.parseFloat(scale[1]) : 1
  }
}

function defineGetter(target: object, name: string, value: number): void {
  Object.defineProperty(target, name, { configurable: true, get: () => value })
}

function defineMethod(target: object, name: string, value: () => unknown): void {
  Object.defineProperty(target, name, { configurable: true, writable: true, value })
}

function emptyRect(): DOMRect {
  return new DOMRect(0, 0, 0, 0)
}

/** An empty DOMRectList: length 0 and item() always null. */
function emptyRectList(): DOMRectList {
  return Object.assign([], { item: (): null => null }) as unknown as DOMRectList
}

if (typeof HTMLElement !== 'undefined') {
  globalThis.ResizeObserver = ResizeObserverStub
  ;(globalThis as { DOMMatrixReadOnly?: unknown }).DOMMatrixReadOnly = DOMMatrixReadOnlyStub
  defineGetter(HTMLElement.prototype, 'offsetWidth', STUB_OFFSET_WIDTH)
  defineGetter(HTMLElement.prototype, 'offsetHeight', STUB_OFFSET_HEIGHT)
  defineGetter(HTMLElement.prototype, 'clientWidth', STUB_CLIENT_WIDTH)
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => null })
  Element.prototype.scrollIntoView = (): void => {}
  // jsdom has no SVG layout: React Flow measures edge labels with getBBox.
  defineMethod(SVGElement.prototype, 'getBBox', emptyRect)
  // jsdom has no text layout: CodeMirror's selection and cursor layers ask ranges for rects.
  defineMethod(Range.prototype, 'getClientRects', emptyRectList)
  defineMethod(Range.prototype, 'getBoundingClientRect', emptyRect)

  afterEach(() => {
    cleanup()
  })
}
