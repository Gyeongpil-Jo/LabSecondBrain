import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import rehypeRaw from 'rehype-raw'
import rehypeSanitize, { defaultSchema } from 'rehype-sanitize'
import { MarkdownPreview } from '@/components/markdown/MarkdownPreview'
import { previewPipeline } from '@/components/markdown/pipeline'
import { rehypeCallouts } from '@/components/markdown/rehypeCallouts'
import { rehypeWikilinks } from '@/components/markdown/rehypeWikilinks'
import { getUi, initUi } from '@/lib/store'
import { bindNavigation, workspaceUrl, type NavigationTarget } from '@/nav'
import { json, mockApi } from '@/test/api'

const NOTE = `---
type: sim_run
input: "[[INP-261110-01]]"
---
# 분석 노트

Link [[INP-261110-01]], alias [[Radius of gyration|회전 반경]], heading [[SPR-npt298-v1#Equilibration]], same [[#분석 노트]].
Embed ![[RMSD plot.png|300x200]] and note embed ![[SYSYS-001]] and pdf ![[paper.pdf#page=3]].

| input | note |
| --- | --- |
| [[INP-261110-02\\|INP2]] | ok |

\`literal [[not a link]]\` and <kbd>[[kbd link]]</kbd> and H<sub>2</sub>O.

\`\`\`
[[in fence]]
\`\`\`
`

const HOSTILE = `<script>window.__pwned = 1</script>
<img src="x" onerror="window.__pwned = 2">
<iframe src="https://evil.example.net/frame.html"></iframe>
<a href="javascript:alert(1)" onclick="alert(2)" style="color:red" class="internal-link" data-target="spoof">raw anchor</a>
<div class="callout" data-callout="danger">forged callout</div>
<img class="embed-image" src="/api/attachments/by-name?name=secret.png" data-target="secret.png">

[md js link](javascript:alert(3)) ![x](javascript:alert(4))

<svg onload="alert(5)"><circle r="5"/></svg> <math><mi>x</mi></math> <form action="https://evil.example.net"><input name="q"></form>
<video src="https://evil.example.net/v.mp4"></video><style>body{display:none}</style>
<div id="root" name="config" data-x="1">clobber</div>

Real [[Note A]].
`

function links(container: HTMLElement): HTMLAnchorElement[] {
  return [...container.querySelectorAll<HTMLAnchorElement>('a.internal-link')]
}

function pluginOf(entry: unknown): unknown {
  return Array.isArray(entry) ? entry[0] : entry
}

beforeEach(() => {
  initUi({ language: 'en' })
})

describe('MarkdownPreview pipeline', () => {
  it('test_preview_plugin_order_sanitises_before_decorating', () => {
    const note = previewPipeline({ variant: 'note' })
    expect(note.rehypePlugins.map(pluginOf)).toEqual([rehypeRaw, rehypeSanitize, rehypeWikilinks, rehypeCallouts])
    expect((note.rehypePlugins[1] as unknown[])[1]).toBe(defaultSchema)
    const model = previewPipeline({ variant: 'model' })
    expect(model.rehypePlugins.map(pluginOf)).toEqual([rehypeSanitize, rehypeWikilinks, rehypeCallouts])

    // Raw HTML cannot forge the markers the decorating steps emit; the real wikilink still gets them.
    const { container } = render(<MarkdownPreview source={HOSTILE} variant="note" />)
    expect(links(container).map((a) => a.dataset.target)).toEqual(['Note A'])
    expect(container.querySelector('[data-target="spoof"], [data-target="secret.png"], [data-callout]')).toBeNull()
    expect(container.querySelector('.callout, img.embed-image')).toBeNull()
  })

  it('test_preview_script_iframe_and_event_attributes_removed', () => {
    const { container } = render(<MarkdownPreview source={HOSTILE} variant="note" />)
    expect((window as { __pwned?: number }).__pwned).toBeUndefined()
    for (const selector of ['script', 'iframe', 'video', 'svg', 'math', 'form', 'style']) {
      expect(container.querySelector(selector), selector).toBeNull()
    }
    for (const element of container.querySelectorAll('*')) {
      const names = [...element.attributes].map((attribute) => attribute.name)
      expect(names.filter((name) => name.startsWith('on') || name === 'style')).toEqual([])
    }
    expect(container.innerHTML).not.toMatch(/javascript:/i)
    expect(container.querySelector('#root')).toBeNull()
    expect(container.querySelector('#user-content-root')?.getAttribute('data-x')).toBeNull()
    expect(container.querySelector('[name="user-content-config"]')).not.toBeNull()
  })

  it('test_preview_frontmatter_block_not_rendered', () => {
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" />)
    expect(container.textContent).not.toContain('type: sim_run')
    expect(container.querySelector('hr')).toBeNull()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('분석 노트')
    // Without the closing fence the block is body text.
    const open = render(<MarkdownPreview source={'---\ntype: sim_run\n\nbody'} variant="note" />)
    expect(open.container.textContent).toContain('type: sim_run')
  })

  it('test_preview_wikilink_alias_and_heading_become_internal_link', () => {
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" />)
    expect(links(container).map((a) => [a.dataset.target, a.dataset.subpath ?? null, a.textContent])).toEqual([
      ['INP-261110-01', null, 'INP-261110-01'],
      ['Radius of gyration', null, '회전 반경'],
      ['SPR-npt298-v1', 'Equilibration', 'SPR-npt298-v1#Equilibration'],
      ['', '분석 노트', '#분석 노트'],
      ['SYSYS-001', null, 'SYSYS-001'],
      ['paper.pdf', 'page=3', 'paper.pdf#page=3'],
      ['INP-261110-02', null, 'INP2'],
    ])
    for (const a of links(container)) expect(a.getAttribute('href')).toBeNull()
    const embeds = links(container).filter((a) => a.classList.contains('is-embed'))
    expect(embeds.map((a) => a.dataset.target)).toEqual(['SYSYS-001', 'paper.pdf'])
    expect(embeds[0]?.querySelector('svg[aria-label="Embedded file"]')).not.toBeNull()
  })

  it('test_preview_wikilink_unresolved_class_from_note_exists', () => {
    const noteExists = (target: string): boolean | undefined =>
      target === 'INP-261110-01' ? true : target === 'SYSYS-001' ? false : undefined
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" noteExists={noteExists} />)
    const unresolved = links(container).filter((a) => a.classList.contains('is-unresolved'))
    expect(unresolved.map((a) => a.dataset.target)).toEqual(['SYSYS-001'])
    expect(unresolved[0]?.getAttribute('title')).toBe('No note with this name yet')
  })

  it('test_preview_image_embed_uses_attachment_endpoint_with_width', () => {
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" />)
    const img = container.querySelector<HTMLImageElement>('img.embed-image')
    expect(img?.getAttribute('src')).toBe('/api/attachments/by-name?name=RMSD%20plot.png')
    expect(img?.getAttribute('width')).toBe('300')
    expect(img?.getAttribute('height')).toBe('200')
    expect(img?.getAttribute('loading')).toBe('lazy')
    fireEvent.error(img as HTMLImageElement)
    expect(container.querySelector('img.embed-image')).toBeNull()
    expect(container.querySelector('.embed-missing')?.textContent).toContain('Image not available: RMSD plot.png')
  })

  it('test_preview_wikilink_inside_code_left_as_text', () => {
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" />)
    const inline = [...container.querySelectorAll('code')].find((code) => code.textContent?.includes('not a link'))
    expect(inline?.textContent).toBe('literal [[not a link]]')
    expect(container.querySelector('kbd')?.textContent).toBe('[[kbd link]]')
    expect(container.querySelector('pre code')?.textContent).toBe('[[in fence]]\n')
    expect(container.querySelector('code a, kbd a, pre a')).toBeNull()
  })

  it('test_preview_model_variant_renders_no_img_and_no_raw_html', () => {
    const source = [
      'See <b>bold</b> <img src="https://example.com/x.png"> and ![[RMSD plot.png|300]] and ![remote](https://example.com/y.png).',
      '',
      'Known [[Known Note]], unknown [[Unknown Note]], pending [[Later]].',
    ].join('\n')
    const noteExists = (target: string): boolean | undefined =>
      target === 'Known Note' || target === 'RMSD plot.png' ? true : target === 'Unknown Note' ? false : undefined
    const { container } = render(<MarkdownPreview source={source} variant="model" noteExists={noteExists} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).not.toContain('<b>')
    expect(links(container).map((a) => [a.dataset.target, a.textContent])).toEqual([
      ['RMSD plot.png', 'RMSD plot.png'],
      ['Known Note', 'Known Note'],
    ])
    expect(container.textContent).toContain('unknown [[Unknown Note]], pending [[Later]]')
    const remote = [...container.querySelectorAll('a')].find((a) => a.textContent === 'remote')
    expect(remote?.getAttribute('href')).toBe('https://example.com/y.png')
    expect(remote?.getAttribute('rel')).toBe('noopener noreferrer')

    // While the answer streams every wikilink stays text (06 3.5).
    const streaming = render(<MarkdownPreview source={source} variant="model" streaming noteExists={noteExists} />)
    expect(links(streaming.container)).toEqual([])
  })

  it('test_preview_note_variant_markdown_images_and_links_follow_scheme_rules', () => {
    const onOpenNote = vi.fn()
    const source = [
      '![https](https://example.com/a.png) ![http](http://example.com/b.png) ![vault](Figures/RMSD%20plot.png)',
      '',
      '[web](https://example.com) [mail](mailto:a@example.com) [other](ftp://example.com/x) [note](Notes/Run%2001.md#Result) [^1]',
      '',
      '[^1]: Footnote.',
    ].join('\n')
    const { container } = render(<MarkdownPreview source={source} variant="note" onOpenNote={onOpenNote} />)
    const images = [...container.querySelectorAll('img')]
    expect(images.map((img) => img.getAttribute('src'))).toEqual([
      'https://example.com/a.png',
      '/api/attachments/by-name?name=Figures%2FRMSD%20plot.png',
    ])
    const http = [...container.querySelectorAll('a')].find((a) => a.textContent === 'http')
    expect(http?.getAttribute('href')).toBe('http://example.com/b.png')
    for (const label of ['web', 'mail']) {
      const anchor = [...container.querySelectorAll('a')].find((a) => a.textContent === label)
      expect(anchor?.getAttribute('target')).toBe('_blank')
      expect(anchor?.getAttribute('rel')).toBe('noopener noreferrer')
    }
    expect([...container.querySelectorAll('a')].some((a) => a.textContent === 'other')).toBe(false)
    expect(container.textContent).toContain('other')
    const note = links(container).find((a) => a.textContent === 'note')
    fireEvent.click(note as HTMLAnchorElement)
    expect(onOpenNote).toHaveBeenCalledWith('Notes/Run 01', 'Result')
    expect(container.querySelector('a[data-footnote-ref]')?.getAttribute('href')).toBe('#user-content-fn-1')
  })

  it('test_preview_callouts_render_canonical_type_title_and_fold', () => {
    const source = [
      '> [!faq]- 자주 묻는 질문',
      '> Body **bold** with [[SYSYS-001]].',
      '',
      '> [!tip]+',
      '> Open.',
      '',
      '> [!custom] Custom',
      '',
      '> plain quote',
    ].join('\n')
    const { container } = render(<MarkdownPreview source={source} variant="note" />)
    const callouts = [...container.querySelectorAll<HTMLElement>('.callout')]
    expect(callouts.map((c) => [c.tagName, c.dataset.callout, c.hasAttribute('open')])).toEqual([
      ['DETAILS', 'question', false],
      ['DETAILS', 'tip', true],
      ['DIV', 'note', false],
    ])
    expect(callouts[0]?.querySelector('summary.callout-title')?.textContent).toBe('자주 묻는 질문')
    expect(callouts[0]?.querySelector('.callout-content strong')?.textContent).toBe('bold')
    expect(callouts[0]?.querySelector('.callout-content a.internal-link')?.textContent).toBe('SYSYS-001')
    expect(callouts[1]?.querySelector('.callout-title')?.textContent).toBe('Tip')
    expect(callouts[2]?.querySelector('.callout-title')?.textContent).toBe('Custom')
    expect(container.querySelectorAll('blockquote')).toHaveLength(1)
  })

  it('test_preview_math_renders_with_katex_lazily', async () => {
    const source = 'Inline $I_c R_n$ and block:\n\n$$\n\\int_0^1 x^2\\,dx\n$$\n\nBad $\\frac{1}{$ here.'
    const { container } = render(<MarkdownPreview source={source} variant="note" />)
    await waitFor(() => expect(container.querySelectorAll('.katex').length).toBeGreaterThanOrEqual(2))
    expect(container.querySelector('.math-display .katex-display')).not.toBeNull()
    expect(container.querySelector('.math-inline .katex')).not.toBeNull()
    await waitFor(() => expect(container.querySelector('.katex-error')?.textContent).toContain('\\frac{1}{'))
  })

  it('test_preview_mermaid_fence_renders_pele_block', async () => {
    const source = '```mermaid\nflowchart LR\n  system --> sim_run\n```\n\n```python\nprint(1)\n```'
    const { container } = render(<MarkdownPreview source={source} variant="note" />)
    await waitFor(() => expect(container.querySelector('.mermaid-block .pele-host svg.pele')).not.toBeNull())
    expect(container.querySelector('.mermaid-block')?.getAttribute('data-mermaid-state')).toBe('ok')
    expect(container.querySelector('pre code.language-python')?.textContent).toBe('print(1)\n')
  })

  it('test_preview_streaming_open_mermaid_fence_shown_as_code', async () => {
    const closed = '```mermaid\nflowchart LR\n  A --> B\n```\n\n'
    const source = `${closed}Then:\n\n\`\`\`mermaid\nflowchart LR\n  C --> D[unfinished`
    const { container } = render(<MarkdownPreview source={source} variant="model" streaming />)
    const pending = container.querySelector('.mermaid-pending')
    expect(pending?.textContent).toContain('Receiving diagram…')
    expect(pending?.querySelector('pre code.language-mermaid')?.textContent).toBe('flowchart LR\n  C --> D[unfinished')
    await waitFor(() => expect(container.querySelectorAll('.mermaid-block')).toHaveLength(1))
    expect(container.querySelector('[data-mermaid-state="error"]')).toBeNull()
  })

  it('test_preview_same_note_heading_link_scrolls_to_heading', () => {
    const onOpenNote = vi.fn()
    const scrolled: string[] = []
    const spy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      scrolled.push(this.textContent ?? '')
    })
    const { container } = render(<MarkdownPreview source={NOTE} variant="note" onOpenNote={onOpenNote} />)
    fireEvent.click(links(container).find((a) => a.dataset.target === '') as HTMLAnchorElement)
    expect(scrolled).toEqual(['분석 노트'])
    expect(onOpenNote).not.toHaveBeenCalled()
    fireEvent.keyDown(links(container)[2] as HTMLAnchorElement, { key: 'Enter' })
    expect(onOpenNote).toHaveBeenCalledWith('SPR-npt298-v1', 'Equilibration')
    spy.mockRestore()
  })

  it('test_preview_scroll_target_scrolls_to_heading_once_per_key', () => {
    const scrolled: string[] = []
    const spy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      scrolled.push(`${this.tagName}:${this.textContent ?? ''}`)
    })
    const source = '# Title\n\nIntro mentions Result.\n\n## Result\n\nText.\n\n## Result\n'
    const { rerender } = render(
      <MarkdownPreview source={source} variant="note" scrollTarget={{ heading: ' Result ', key: 'k1' }} />,
    )
    expect(scrolled).toEqual(['H2:Result'])
    // Typing in the note does not scroll again for the same request.
    rerender(
      <MarkdownPreview source={`${source}\nmore`} variant="note" scrollTarget={{ heading: 'Result', key: 'k1' }} />,
    )
    expect(scrolled).toHaveLength(1)
    // A new request (another click on the link) scrolls again.
    rerender(<MarkdownPreview source={source} variant="note" scrollTarget={{ heading: 'Title', key: 'k2' }} />)
    expect(scrolled).toEqual(['H2:Result', 'H1:Title'])
    spy.mockRestore()
  })

  it('test_preview_scroll_target_without_matching_heading_does_nothing', () => {
    const spy = vi.spyOn(Element.prototype, 'scrollIntoView')
    render(<MarkdownPreview source={'# Other'} variant="note" scrollTarget={{ heading: 'Missing', key: 'k1' }} />)
    expect(spy).not.toHaveBeenCalled()
    spy.mockRestore()
  })
})

describe('MarkdownPreview link resolution', () => {
  it('test_wikilink_click_opens_path_from_notes_resolve_and_reports_ambiguous', async () => {
    const navigate = vi.fn<(to: string) => void>()
    const unbind = bindNavigation({ navigate })
    const api = mockApi({
      'GET /api/notes/resolve': (request) =>
        request.query.get('target') === 'Plan'
          ? json({ path: null, ambiguous: true })
          : json({ path: '17_Systems/SYSYS-001.md', ambiguous: false }),
    })
    const { container } = render(<MarkdownPreview source={'[[SYS-001#Result]] and [[Plan]]'} variant="model" />)
    // The model variant links only names the caller knows; without noteExists both stay text.
    expect(links(container)).toEqual([])

    const { openNoteByName } = await import('@/nav')
    const onOpenNote = (target: string): void => void openNoteByName(target, 'notes/a.md')
    const note = render(
      <MarkdownPreview source={'[[SYS-001#Result]] and [[Plan]]'} variant="note" onOpenNote={onOpenNote} />,
    )
    const [first, second] = links(note.container)
    fireEvent.click(first as HTMLAnchorElement)
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(workspaceUrl('17_Systems/SYSYS-001.md')))
    expect(Object.fromEntries(api.calls('GET /api/notes/resolve')[0]?.query ?? [])).toEqual({
      target: 'SYS-001',
      from: 'notes/a.md',
    })

    fireEvent.click(second as HTMLAnchorElement)
    await waitFor(() => expect(getUi().modal).toEqual({ kind: 'noteChooser', target: 'Plan' }))
    expect(getUi().notices.at(-1)?.tone).toBe('warning')
    expect(navigate).toHaveBeenCalledTimes(1)

    // Without onOpenNote the preview resolves through nav.ts itself, without `from`.
    const plain = render(<MarkdownPreview source={'[[SYS-001]]'} variant="note" />)
    fireEvent.click(links(plain.container)[0] as HTMLAnchorElement)
    await waitFor(() => expect(api.calls('GET /api/notes/resolve')).toHaveLength(3))
    expect(api.calls('GET /api/notes/resolve')[2]?.query.get('from')).toBeNull()
    unbind()
  })

  it('test_preview_default_open_passes_link_heading_to_workspace', async () => {
    const navigate = vi.fn<NavigationTarget['navigate']>()
    const unbind = bindNavigation({ navigate })
    mockApi({ 'GET /api/notes/resolve': json({ path: '17_Systems/SYSYS-001.md', ambiguous: false }) })
    const { container } = render(<MarkdownPreview source={'[[SYS-001#Result]] and [[SYS-001#^b1]]'} variant="note" />)
    const [heading, block] = links(container)
    fireEvent.click(heading as HTMLAnchorElement)
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith(workspaceUrl('17_Systems/SYSYS-001.md'), { state: { heading: 'Result' } }),
    )
    fireEvent.click(block as HTMLAnchorElement)
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(2))
    expect(navigate).toHaveBeenLastCalledWith(workspaceUrl('17_Systems/SYSYS-001.md'))
    unbind()
  })
})
