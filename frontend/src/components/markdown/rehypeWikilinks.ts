// Step 8 of the preview pipeline (06 3.1, 3.2). Runs after rehype-sanitize, so the
// class, data-* and src values made here come from the app, never from note HTML.
// It only splits text nodes into elements; it never parses a string as HTML.

import type { Element, ElementContent, Root, Text } from 'hast'
import { SKIP, visitParents } from 'unist-util-visit-parents'
import { attachmentByNameUrl } from '@/api/attachments'
import { embedSize, isImageTarget, splitWikilinks, type WikilinkSegment } from '@/lib/ofm'

export type PreviewVariant = 'note' | 'model'

export type WikilinkOptions = {
  variant: PreviewVariant
  /** false marks a link `is-unresolved`; in the model variant only `true` makes a link. */
  noteExists?: (target: string) => boolean | undefined
  /** A model answer still streaming: every wikilink stays text until the answer is done (06 3.5). */
  streaming?: boolean
}

/** Text inside these elements is left as written (06 3.2). */
const LITERAL_ANCESTORS: ReadonlySet<string> = new Set(['code', 'pre', 'a', 'kbd', 'samp'])

type LinkSegment = Extract<WikilinkSegment, { kind: 'link' }>

function written({ link, inner }: LinkSegment): string {
  return `${link.embed ? '!' : ''}[[${inner}]]`
}

function imageElement({ link }: LinkSegment): Element {
  const { width, height } = embedSize(link.display)
  const caption = width === null ? link.display : null
  return {
    type: 'element',
    tagName: 'img',
    properties: {
      className: ['embed-image'],
      src: attachmentByNameUrl(link.target),
      alt: caption ?? link.target,
      loading: 'lazy',
      dataTarget: link.target,
      ...(width === null ? {} : { width }),
      ...(height === null ? {} : { height }),
    },
    children: [],
  }
}

function linkLabel({ link, inner }: LinkSegment): string {
  if (link.display === null) return inner
  if (link.embed && isImageTarget(link.target) && embedSize(link.display).width !== null) return link.target
  return link.display
}

function toContent(segment: LinkSegment, options: WikilinkOptions): ElementContent {
  const { link } = segment
  if (options.variant === 'note' && link.embed && isImageTarget(link.target)) return imageElement(segment)
  const exists = link.target === '' ? true : options.noteExists?.(link.target)
  if (options.variant === 'model' && (options.streaming === true || exists !== true)) {
    return { type: 'text', value: written(segment) }
  }
  const className = ['internal-link']
  if (link.embed) className.push('is-embed')
  if (exists === false) className.push('is-unresolved')
  return {
    type: 'element',
    tagName: 'a',
    properties: {
      className,
      dataTarget: link.target,
      ...(link.subpath === null ? {} : { dataSubpath: link.subpath }),
      ...(link.embed ? { dataEmbed: 'true' } : {}),
    },
    children: [{ type: 'text', value: linkLabel(segment) }],
  }
}

/** `[[…]]` and `![[…]]` in text nodes become `a.internal-link[data-target]` or `img.embed-image`. */
export function rehypeWikilinks(options: WikilinkOptions) {
  return (tree: Root): undefined => {
    visitParents(tree, 'text', (node: Text, ancestors) => {
      if (!node.value.includes('[[')) return
      if (ancestors.some((ancestor) => ancestor.type === 'element' && LITERAL_ANCESTORS.has(ancestor.tagName))) return
      const segments = splitWikilinks(node.value)
      if (segments.every((segment) => segment.kind === 'text')) return
      const parent = ancestors.at(-1)
      if (!parent || !('children' in parent)) return
      const replacement: ElementContent[] = segments.map((segment) =>
        segment.kind === 'text' ? { type: 'text', value: segment.value } : toContent(segment, options),
      )
      const index = parent.children.indexOf(node)
      parent.children.splice(index, 1, ...replacement)
      return [SKIP, index + replacement.length]
    })
  }
}
