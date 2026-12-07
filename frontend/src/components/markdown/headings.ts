// `[[Note#Heading]]` scrolls to the first heading whose text equals the subpath (06 3.2).

const HEADING_SELECTOR = 'h1, h2, h3, h4, h5, h6'

/**
 * A request to scroll a preview to a heading once it is drawn (`[[Note#Heading]]` opened from elsewhere).
 * A new `key` is a new request: the same heading asked for twice scrolls twice.
 */
export type ScrollTarget = { heading: string; key: string }

/** Scrolls the first matching heading under `root` into view; false when there is none. */
export function scrollToHeading(root: ParentNode | null, heading: string): boolean {
  if (!root) return false
  const wanted = heading.trim()
  for (const element of root.querySelectorAll(HEADING_SELECTOR)) {
    if ((element.textContent ?? '').trim() === wanted) {
      element.scrollIntoView({ block: 'start' })
      return true
    }
  }
  return false
}
