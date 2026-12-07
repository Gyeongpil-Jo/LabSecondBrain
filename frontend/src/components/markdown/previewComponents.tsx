// Step 10 of the preview pipeline (06 3.1–3.4): a, img, pre and code drawn as app
// components. The map is a module constant so React keeps the same component types
// across renders (a PeleMermaid block is updated, not remounted); per-preview values
// come through PreviewContext.

import type { Element, ElementContent } from 'hast'
import { ImageOff, Paperclip } from 'lucide-react'
import {
  createContext,
  lazy,
  Suspense,
  useContext,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'
import type { Components } from 'react-markdown'
import { attachmentByNameUrl } from '@/api/attachments'
import type { PreviewVariant } from '@/components/markdown/rehypeWikilinks'
import { useT } from '@/i18n'

// KaTeX and pele are fetched with the first formula or diagram (06 2.1).
const KatexMath = lazy(() => import('@/components/markdown/KatexMath'))
const PeleMermaid = lazy(() => import('@/components/markdown/PeleMermaid'))

export type PreviewContextValue = {
  variant: PreviewVariant
  /** The text being drawn; positions in the tree point into it. */
  source: string
  /** A streaming answer whose last fence is an open ```mermaid (06 3.5). */
  pendingMermaid: boolean
  openLink: (target: string, subpath: string | null) => void
}

export const PreviewContext = createContext<PreviewContextValue>({
  variant: 'note',
  source: '',
  pendingMermaid: false,
  openLink: () => {},
})

const EXTERNAL_LINK = /^(?:https?|mailto):/i
const URL_SCHEME = /^[a-z][a-z0-9+.-]*:/i
const MARKDOWN_NOTE = /\.md$/i
const NEW_TAB = { target: '_blank', rel: 'noopener noreferrer' } as const

function classNames(node: Element | undefined): string[] {
  const value = node?.properties.className
  return Array.isArray(value) ? value.map(String) : []
}

function stringProperty(node: Element | undefined, name: string): string | null {
  const value = node?.properties[name]
  return typeof value === 'string' ? value : null
}

function textOf(node: ElementContent | undefined): string {
  if (!node) return ''
  if (node.type === 'text') return node.value
  if (node.type === 'element') return node.children.map(textOf).join('')
  return ''
}

/** hast gives fenced code a trailing newline; the diagram and formula text is without it. */
function blockText(node: Element): string {
  return textOf(node).replace(/\r?\n$/, '')
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

/** A scheme-less, non-network URL read as a vault-relative name ('' when it is not one). */
function vaultRelative(url: string): string {
  if (url === '' || URL_SCHEME.test(url) || url.startsWith('//') || url.startsWith('#')) return ''
  const bare = url.split(/[?#]/, 1)[0] ?? ''
  return safeDecode(bare).replace(/^(?:\.\/|\/)+/, '')
}

/** `[text](Folder/Note.md#Heading)` opens the note by name (06 3.2). */
function noteLinkTarget(href: string): { target: string; subpath: string | null } | null {
  const hash = href.indexOf('#')
  const path = vaultRelative(hash < 0 ? href : href.slice(0, hash))
  if (!MARKDOWN_NOTE.test(path)) return null
  const subpath = hash < 0 ? '' : safeDecode(href.slice(hash + 1)).trim()
  return { target: path.replace(MARKDOWN_NOTE, ''), subpath: subpath === '' ? null : subpath }
}

type InternalLinkProps = {
  target: string
  subpath: string | null
  embed?: boolean
  unresolved?: boolean
  children?: ReactNode
}

/** `a.internal-link[data-target]`: no href, so a click never navigates by itself. */
function InternalLink({ target, subpath, embed = false, unresolved = false, children }: InternalLinkProps) {
  const t = useT()
  const { openLink } = useContext(PreviewContext)
  const open = (event: MouseEvent | KeyboardEvent): void => {
    event.preventDefault()
    openLink(target, subpath)
  }
  const className = ['internal-link', embed ? 'is-embed' : '', unresolved ? 'is-unresolved' : '']
    .filter(Boolean)
    .join(' ')
  return (
    <a
      className={className}
      data-target={target}
      data-subpath={subpath ?? undefined}
      role="link"
      tabIndex={0}
      title={unresolved ? t('markdown.unresolvedLink') : undefined}
      onClick={open}
      onKeyDown={(event) => {
        if (event.key === 'Enter') open(event)
      }}
    >
      {embed && <Paperclip aria-label={t('markdown.embedLink')} className="internal-link-icon" />}
      {children}
    </a>
  )
}

type FallbackImageProps = {
  src: string
  alt: string
  name: string
  className?: string
  width?: number | string
  height?: number | string
}

/** An image that turns into a named placeholder when it cannot be loaded (404, 409). */
function FallbackImage({ src, alt, name, className, width, height }: FallbackImageProps) {
  const t = useT()
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  if (failedSrc === src) {
    return (
      <span className="embed-missing">
        <ImageOff aria-hidden="true" className="embed-missing-icon" />
        {t('markdown.imageMissing', { name })}
      </span>
    )
  }
  return (
    <img
      className={className}
      src={src}
      alt={alt}
      loading="lazy"
      width={width}
      height={height}
      onError={() => setFailedSrc(src)}
    />
  )
}

const Anchor: Components['a'] = ({ node, href, children, ...rest }) => {
  if (classNames(node).includes('internal-link')) {
    return (
      <InternalLink
        target={stringProperty(node, 'dataTarget') ?? ''}
        subpath={stringProperty(node, 'dataSubpath')}
        embed={node?.properties.dataEmbed !== undefined}
        unresolved={classNames(node).includes('is-unresolved')}
      >
        {children}
      </InternalLink>
    )
  }
  if (!href) return <span>{children}</span>
  // Footnote references and back-references stay in-page anchors.
  if (href.startsWith('#')) {
    return (
      <a {...rest} href={href}>
        {children}
      </a>
    )
  }
  if (EXTERNAL_LINK.test(href)) {
    return (
      <a {...rest} href={href} {...NEW_TAB}>
        {children}
      </a>
    )
  }
  const note = noteLinkTarget(href)
  if (note) {
    return (
      <InternalLink target={note.target} subpath={note.subpath}>
        {children}
      </InternalLink>
    )
  }
  return <span>{children}</span>
}

const Image: Components['img'] = ({ node, src, alt, width, height }) => {
  const { variant } = useContext(PreviewContext)
  const url = typeof src === 'string' ? src : ''
  const altText = alt ?? ''
  if (classNames(node).includes('embed-image')) {
    const name = stringProperty(node, 'dataTarget') ?? altText
    return <FallbackImage className="embed-image" src={url} alt={altText} name={name} width={width} height={height} />
  }
  const remote = /^https?:/i.test(url)
  // A model answer never loads an address without a click (06 3.4); http: is blocked by the CSP (05 2.3).
  if (remote && (variant === 'model' || /^http:/i.test(url))) {
    return (
      <a href={url} {...NEW_TAB}>
        {altText || url}
      </a>
    )
  }
  if (variant === 'model') return <span>{altText}</span>
  if (remote) return <FallbackImage src={url} alt={altText} name={altText || url} width={width} height={height} />
  const name = vaultRelative(url)
  if (name === '') return <span>{altText}</span>
  return <FallbackImage src={attachmentByNameUrl(name)} alt={altText} name={name} width={width} height={height} />
}

function firstElementChild(node: Element | undefined): Element | undefined {
  return node?.children.find((child): child is Element => child.type === 'element')
}

function MermaidCode({ node, text }: { node: Element | undefined; text: string }) {
  const t = useT()
  const { pendingMermaid, source, openLink } = useContext(PreviewContext)
  const end = node?.position?.end.offset
  // The open fence runs to the end of the text, so only the block ending there is still arriving.
  if (pendingMermaid && end !== undefined && source.slice(end).trim() === '') {
    return (
      <div className="mermaid-pending">
        <p className="mermaid-pending-label">{t('markdown.diagramReceiving')}</p>
        <pre>
          <code className="language-mermaid">{text}</code>
        </pre>
      </div>
    )
  }
  const fallback = (
    <pre>
      <code className="language-mermaid">{text}</code>
    </pre>
  )
  return (
    <Suspense fallback={fallback}>
      <PeleMermaid source={text} onOpenNote={(name) => openLink(name, null)} />
    </Suspense>
  )
}

const Pre: Components['pre'] = ({ node, children, ...rest }) => {
  const code = firstElementChild(node)
  if (code?.tagName === 'code') {
    const classes = classNames(code)
    if (classes.includes('language-mermaid')) return <MermaidCode node={node} text={blockText(code)} />
    if (classes.includes('language-math')) {
      const tex = blockText(code)
      return (
        <Suspense fallback={<pre className="math-fallback">{tex}</pre>}>
          <KatexMath tex={tex} display />
        </Suspense>
      )
    }
  }
  return <pre {...rest}>{children}</pre>
}

/** Inline code; `code.language-math` outside a `pre` is inline math. */
const Code: Components['code'] = ({ node, children, className }) => {
  if (classNames(node).includes('language-math')) {
    const tex = textOf(node)
    return (
      <Suspense fallback={<code className="math-fallback">{tex}</code>}>
        <KatexMath tex={tex} />
      </Suspense>
    )
  }
  return <code className={className}>{children}</code>
}

export const PREVIEW_COMPONENTS: Components = { a: Anchor, img: Image, pre: Pre, code: Code }
