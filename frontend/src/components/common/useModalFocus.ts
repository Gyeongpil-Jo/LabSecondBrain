// Focus handling shared by Dialog and Drawer: move focus in when opened, keep
// Tab inside, close on Escape, give focus back to the opener when closed.

import { useEffect, useRef, type KeyboardEvent, type RefObject } from 'react'

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
  '[contenteditable="true"]',
].join(',')

function focusables(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => !element.hasAttribute('inert') && element.getAttribute('aria-hidden') !== 'true',
  )
}

export function useModalFocus(
  open: boolean,
  container: RefObject<HTMLElement | null>,
  onClose: () => void,
  initialFocus?: RefObject<HTMLElement | null>,
): { onKeyDown: (event: KeyboardEvent<HTMLElement>) => void } {
  const latestClose = useRef(onClose)
  useEffect(() => {
    latestClose.current = onClose
  })

  useEffect(() => {
    if (!open) return
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const element = container.current
    if (element !== null) {
      const first = initialFocus?.current ?? focusables(element)[0] ?? element
      first.focus()
    }
    return () => {
      if (opener !== null && opener.isConnected) opener.focus()
    }
  }, [open, container, initialFocus])

  const onKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    if (event.key === 'Escape') {
      event.stopPropagation()
      event.preventDefault()
      latestClose.current()
      return
    }
    if (event.key !== 'Tab') return
    const element = container.current
    if (element === null) return
    const items = focusables(element)
    const first = items[0]
    const last = items[items.length - 1]
    if (first === undefined || last === undefined) {
      event.preventDefault()
      element.focus()
      return
    }
    const active = document.activeElement
    if (event.shiftKey && (active === first || active === element)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && active === last) {
      event.preventDefault()
      first.focus()
    }
  }

  return { onKeyDown }
}
