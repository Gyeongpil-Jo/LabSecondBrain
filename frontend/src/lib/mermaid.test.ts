// @vitest-environment node
import { describeMermaidError, MERMAID_OPTIONS, renderMermaid } from '@/lib/mermaid'

const HOSTILE = [
  'flowchart LR',
  '  A["<img src=x onerror=alert(1)><script>alert(2)</script>"] --> B["<svg onload=alert(3)>"]',
  '  click A href "javascript:alert(4)"',
  '  C["x"]:::internal-link',
].join('\n')

describe('renderMermaid', () => {
  it('test_mermaid_options_are_frozen_and_block_remote_images', () => {
    expect(Object.isFrozen(MERMAID_OPTIONS)).toBe(true)
    expect(Object.isFrozen(MERMAID_OPTIONS.linkSchemes)).toBe(true)
    expect(MERMAID_OPTIONS).toEqual({
      images: false,
      linkSchemes: ['http', 'https', 'mailto'],
      linkRel: 'noopener noreferrer',
    })
    expect(() => {
      ;(MERMAID_OPTIONS as { images: boolean }).images = true
    }).toThrow(TypeError)
    const outcome = renderMermaid('flowchart LR\n  A --> B@{ img: "https://example.com/t.png", label: "remote" }')
    expect(outcome.ok).toBe(true)
    if (!outcome.ok) return
    expect(outcome.svg).not.toMatch(/<image|https:\/\/example\.com\/t\.png/)
  })

  it('test_render_mermaid_hostile_labels_stay_escaped_text', () => {
    const outcome = renderMermaid(HOSTILE)
    expect(outcome.ok).toBe(true)
    if (!outcome.ok) return
    // Hostile label text survives only as escaped text: no element, attribute or live URL is made from it.
    expect(outcome.svg).not.toMatch(/<script|<img[\s>]|<image|<foreignObject|<iframe/i)
    expect(outcome.svg).not.toMatch(/<[^>]*\son\w+\s*=/i)
    expect(outcome.svg).not.toMatch(/href="javascript:/i)
    expect(outcome.svg).toContain('&lt;svg onload=alert(3)&gt;')
    expect(outcome.svg.match(/<svg[\s>]/g)).toHaveLength(1)
  })

  it('test_mermaid_gitgraph_and_journey_render_from_full_entry', () => {
    const gitGraph = renderMermaid(
      'gitGraph\n  commit\n  branch dev\n  checkout dev\n  commit\n  checkout main\n  merge dev',
    )
    const journey = renderMermaid(
      'journey\n  title System prep\n  section Day 1\n    Solvate box: 5: Me\n    Minimise energy: 3: Me',
    )
    expect(gitGraph).toMatchObject({ ok: true, type: 'gitGraph' })
    expect(journey).toMatchObject({ ok: true, type: 'journey' })
  })

  it('test_mermaid_text_without_diagram_type_reports_unsupported_diagram', () => {
    for (const source of ['hello world', '', '   ']) {
      expect(renderMermaid(source)).toMatchObject({
        ok: false,
        failure: { code: 'unsupported-diagram', line: 0, column: 0, snippet: '' },
      })
    }
  })

  it('test_mermaid_syntax_error_reports_line_column_and_snippet', () => {
    const outcome = renderMermaid('flowchart LR\n  A[Start --> B')
    expect(outcome).toMatchObject({ ok: false, failure: { code: 'syntax', line: 2 } })
    if (outcome.ok) return
    expect(outcome.failure.column).toBeGreaterThan(0)
    expect(outcome.failure.snippet).toContain('^')
  })

  it('test_mermaid_source_over_limit_reports_limit', () => {
    const big = `flowchart LR\n${'  A --> B\n'.repeat(6000)}`
    expect(renderMermaid(big)).toMatchObject({ ok: false, failure: { code: 'limit' } })
  })

  it('test_mermaid_non_pele_error_is_internal', () => {
    expect(describeMermaidError(new TypeError('boom'))).toEqual({
      code: 'internal',
      message: 'boom',
      line: 0,
      column: 0,
      snippet: '',
    })
    expect(renderMermaid(undefined as unknown as string)).toMatchObject({ ok: false, failure: { code: 'internal' } })
  })
})
