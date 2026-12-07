import { fireEvent, render } from '@testing-library/react'
import { StrictMode } from 'react'
import { PeleMermaid } from '@/components/markdown/PeleMermaid'
import * as mermaid from '@/lib/mermaid'
import { initUi } from '@/lib/store'

vi.mock('@/lib/mermaid', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/mermaid')>()
  return { ...actual, mountMermaid: vi.fn(actual.mountMermaid) }
})

const FLOW = 'flowchart LR\n  A[시료 준비] --> B[측정]'
const SEQUENCE = 'sequenceDiagram\n  Alice->>Bob: hi'
const BROKEN = 'flowchart LR\n  A["<b>bold</b>" --> B'
const LINKS = [
  'flowchart LR',
  '  A["Sample A-01"]:::internal-link --> B["docs"]',
  '  C["bad"]:::internal-link',
  '  click B href "https://example.com/docs"',
  '  click C href "./relative/note.md"',
].join('\n')

function block(container: HTMLElement): HTMLElement {
  const element = container.querySelector<HTMLElement>('div.mermaid-block')
  if (!element) throw new Error('no .mermaid-block')
  return element
}

beforeEach(() => {
  initUi({ language: 'en' })
  vi.mocked(mermaid.mountMermaid).mockClear()
})

describe('PeleMermaid', () => {
  it('test_mermaid_draws_into_pele_host_with_ok_state', () => {
    const { container } = render(<PeleMermaid source={FLOW} />)
    const host = block(container).querySelector(':scope > div.pele-host')
    expect(host?.querySelector('svg.pele.pele-flowchart')).not.toBeNull()
    expect(container.querySelector('.pele-label')?.textContent).toBe('시료 준비')
    expect(block(container).dataset.mermaidState).toBe('ok')
  })

  it('test_mermaid_hostile_labels_produce_no_script_or_handler', () => {
    const { container } = render(
      <PeleMermaid source={'flowchart LR\n  A["<img src=x onerror=alert(1)><script>alert(2)</script>"] --> B'} />,
    )
    expect(container.querySelector('svg.pele')).not.toBeNull()
    expect(container.querySelector('img, script, iframe, foreignObject, image')).toBeNull()
    for (const element of container.querySelectorAll('*')) {
      expect([...element.attributes].filter((attribute) => attribute.name.startsWith('on'))).toEqual([])
    }
  })

  it('test_mermaid_syntax_error_sets_error_state_and_shows_code_and_line_as_text', () => {
    const { container } = render(<PeleMermaid source={BROKEN} />)
    const element = block(container)
    expect(element.dataset.mermaidState).toBe('error')
    // pele's own English message stays inside the host; the app adds its caption outside it.
    expect(element.querySelector('.pele-host .pele-error')?.textContent).toContain('Parse error on line 2')
    const caption = element.querySelector('.mermaid-error')
    expect(caption?.closest('.pele-host')).toBeNull()
    expect(caption?.textContent).toContain('Diagram syntax error.')
    expect(caption?.textContent).toMatch(/Line 2, column \d+/)
    // The source is shown as text: the <b> in it never becomes an element.
    const source = element.querySelector('details.mermaid-source pre')
    expect(source?.textContent).toBe(BROKEN)
    expect(container.querySelector('b')).toBeNull()
  })

  it('test_mermaid_error_caption_uses_korean_message_without_position', () => {
    initUi({ language: 'ko' })
    const { container } = render(<PeleMermaid source="hello world" />)
    const caption = block(container).querySelector('.mermaid-error')
    expect(block(container).dataset.mermaidState).toBe('error')
    expect(caption?.textContent).toBe('알 수 없는 다이어그램 종류입니다.')
  })

  it('test_mermaid_source_change_updates_without_remount', () => {
    const { container, rerender } = render(<PeleMermaid source={FLOW} />)
    const host = container.querySelector('.pele-host')
    rerender(<PeleMermaid source={SEQUENCE} />)
    expect(container.querySelector('.pele-host')).toBe(host)
    expect(container.querySelectorAll('svg.pele')).toHaveLength(1)
    expect(container.querySelector('svg.pele')?.classList.contains('pele-sequence')).toBe(true)
    rerender(<PeleMermaid source={BROKEN} />)
    expect(block(container).dataset.mermaidState).toBe('error')
    expect(container.querySelector<SVGSVGElement>('svg.pele-sequence')?.style.opacity).toBe('0.4')
    rerender(<PeleMermaid source={FLOW} />)
    expect(block(container).dataset.mermaidState).toBe('ok')
    expect(container.querySelector('.pele-host')).toBe(host)
    expect(mermaid.mountMermaid).toHaveBeenCalledTimes(1)
  })

  it('test_mermaid_internal_link_click_calls_on_open_note_and_prevents_default', () => {
    const onOpenNote = vi.fn()
    const onOpenExternal = vi.fn()
    const { container } = render(<PeleMermaid source={LINKS} onOpenNote={onOpenNote} onOpenExternal={onOpenExternal} />)
    const internal = container.querySelector('a.internal-link[data-href="Sample A-01"] text')
    expect(internal).not.toBeNull()
    expect(fireEvent.click(internal as Element)).toBe(false)
    expect(onOpenNote).toHaveBeenCalledWith('Sample A-01')

    const external = container.querySelector('a[href^="https://example.com/docs"]')
    expect(fireEvent.click(external as Element)).toBe(false)
    expect(onOpenExternal).toHaveBeenCalledWith('https://example.com/docs')

    const relative = container.querySelector('a[href="./relative/note.md"]')
    expect(relative).not.toBeNull()
    expect(fireEvent.click(relative as Element)).toBe(false)
    expect(onOpenNote).toHaveBeenCalledTimes(1)
    expect(onOpenExternal).toHaveBeenCalledTimes(1)
  })

  it('test_mermaid_external_link_default_opens_new_window_without_opener', () => {
    const open = vi.fn()
    vi.stubGlobal('open', open)
    const { container } = render(<PeleMermaid source={LINKS} />)
    fireEvent.click(container.querySelector('a[href^="https://example.com/docs"]') as Element)
    expect(open).toHaveBeenCalledWith('https://example.com/docs', '_blank', 'noopener,noreferrer')
  })

  it('test_mermaid_zoom_labels_follow_language', () => {
    initUi({ language: 'ko' })
    const { container } = render(<PeleMermaid source={FLOW} />)
    const labels = [...container.querySelectorAll('.pele-zoom button')].map((button) =>
      button.getAttribute('aria-label'),
    )
    if (labels.length > 0) expect(labels).toEqual(['확대', '축소', '확대 초기화'])
    expect(vi.mocked(mermaid.mountMermaid).mock.calls[0]?.[2].zoomLabels).toEqual({
      zoomIn: '확대',
      zoomOut: '축소',
      reset: '확대 초기화',
    })
  })

  it('test_mermaid_strict_mode_keeps_a_single_drawing', () => {
    const { container, unmount } = render(
      <StrictMode>
        <PeleMermaid source={FLOW} />
      </StrictMode>,
    )
    expect(container.querySelectorAll('svg.pele')).toHaveLength(1)
    expect(() => unmount()).not.toThrow()
  })
})
