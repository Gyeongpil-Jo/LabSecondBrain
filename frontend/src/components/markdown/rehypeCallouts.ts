// Step 9 of the preview pipeline (06 3.1, 3.3): a block quote whose first line is
// `[!type]`, `[!type]+` or `[!type]-` becomes a callout. Runs after sanitising, on
// the tree only.
//
//   no fold mark: <div class="callout" data-callout="<canonical>"><div class="callout-title">…
//   + or -:       <details class="callout" data-callout="<canonical>" [open]><summary class="callout-title">…
//   body:         <div class="callout-content">…</div>

import type { Element, ElementContent, Root } from 'hast'
import { visitParents } from 'unist-util-visit-parents'
import { matchCalloutMarker } from '@/lib/ofm'

function isElement(node: unknown, tagName?: string): node is Element {
  if (typeof node !== 'object' || node === null) return false
  const element = node as Element
  return element.type === 'element' && (tagName === undefined || element.tagName === tagName)
}

function isBlank(children: ElementContent[]): boolean {
  return children.every((child) => child.type === 'text' && child.value.trim() === '')
}

/** Splits the first paragraph at its first line break into title and body. */
function splitFirstLine(children: ElementContent[]): { title: ElementContent[]; body: ElementContent[] } {
  const title: ElementContent[] = []
  const body: ElementContent[] = []
  let inTitle = true
  for (const child of children) {
    if (!inTitle) {
      body.push(child)
    } else if (isElement(child, 'br')) {
      inTitle = false
    } else if (child.type === 'text' && child.value.includes('\n')) {
      const newline = child.value.indexOf('\n')
      const head = child.value.slice(0, newline)
      const tail = child.value.slice(newline + 1)
      if (head !== '') title.push({ type: 'text', value: head })
      if (tail !== '') body.push({ type: 'text', value: tail })
      inTitle = false
    } else {
      title.push(child)
    }
  }
  return { title, body }
}

function defaultTitle(type: string): string {
  return type.charAt(0).toUpperCase() + type.slice(1)
}

export function rehypeCallouts() {
  return (tree: Root): undefined => {
    visitParents(tree, 'element', (node: Element) => {
      if (node.tagName !== 'blockquote') return
      const firstParagraph = node.children.find((child) => child.type !== 'text' || child.value.trim() !== '')
      if (!isElement(firstParagraph, 'p')) return
      const firstText = firstParagraph.children[0]
      if (firstText?.type !== 'text') return
      const marker = matchCalloutMarker(firstText.value)
      if (!marker) return

      const rest = firstText.value.slice(marker.length)
      const inline: ElementContent[] = [
        ...(rest === '' ? [] : [{ type: 'text', value: rest } satisfies ElementContent]),
        ...firstParagraph.children.slice(1),
      ]
      const { title, body } = splitFirstLine(inline)
      const titleChildren: ElementContent[] = isBlank(title)
        ? [{ type: 'text', value: defaultTitle(marker.type) }]
        : title
      const others = node.children.filter((child) => child !== firstParagraph)
      const content: ElementContent[] = [
        ...(isBlank(body) ? [] : [{ type: 'element', tagName: 'p', properties: {}, children: body } satisfies Element]),
        ...others,
      ]
      const foldable = marker.fold !== null
      node.tagName = foldable ? 'details' : 'div'
      node.properties = {
        className: ['callout'],
        dataCallout: marker.canonical,
        ...(marker.fold === '+' ? { open: true } : {}),
      }
      node.children = [
        {
          type: 'element',
          tagName: foldable ? 'summary' : 'div',
          properties: { className: ['callout-title'] },
          children: titleChildren,
        },
        { type: 'element', tagName: 'div', properties: { className: ['callout-content'] }, children: content },
      ]
    })
  }
}
