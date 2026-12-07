// @vitest-environment node

import {
  canonicalCallout,
  embedSize,
  extractWikilinks,
  isImageTarget,
  matchCalloutMarker,
  parseCallout,
  splitWikilinks,
  type Callout,
  type EmbedSize,
  type WikilinkRef,
} from '@/lib/ofm'
import { loadSharedJson } from '@/test/shared'

type Vector<In, Out> = { in: In; out: Out }
type OfmVectors = {
  wikilinks: Vector<string, WikilinkRef[]>[]
  embed_sizes: Vector<string, EmbedSize>[]
  callouts: Vector<string, Callout | null>[]
}

const WIKILINK_VECTORS = 25
const EMBED_SIZE_VECTORS = 6
const CALLOUT_VECTORS = 28

describe('ofm shared vectors (06 10.3)', () => {
  const vectors = loadSharedJson<OfmVectors>('ofm/ofm_vectors.json')

  it('test_shared_ofm_vectors_match_wikilinks_embed_sizes_and_callouts', () => {
    expect(vectors.wikilinks).toHaveLength(WIKILINK_VECTORS)
    expect(vectors.embed_sizes).toHaveLength(EMBED_SIZE_VECTORS)
    expect(vectors.callouts).toHaveLength(CALLOUT_VECTORS)
    for (const vector of vectors.wikilinks) expect(extractWikilinks(vector.in), vector.in).toEqual(vector.out)
    for (const vector of vectors.embed_sizes) {
      const [link] = extractWikilinks(vector.in)
      expect(embedSize(link?.display ?? null), vector.in).toEqual(vector.out)
    }
    for (const vector of vectors.callouts) expect(parseCallout(vector.in), vector.in).toEqual(vector.out)
  })
})

describe('ofm helpers', () => {
  it('test_split_wikilinks_keeps_text_between_links_and_the_inner_text', () => {
    expect(splitWikilinks('a [[B#h|bee]] c ![[x.png|20]]')).toEqual([
      { kind: 'text', value: 'a ' },
      {
        kind: 'link',
        inner: 'B#h|bee',
        link: { embed: false, target: 'B', subpath: 'h', display: 'bee' },
      },
      { kind: 'text', value: ' c ' },
      { kind: 'link', inner: 'x.png|20', link: { embed: true, target: 'x.png', subpath: null, display: '20' } },
    ])
  })

  it('test_split_wikilinks_blank_target_stays_text', () => {
    expect(splitWikilinks('[[ ]] and [[|alias]]')).toEqual([{ kind: 'text', value: '[[ ]] and [[|alias]]' }])
  })

  it('test_is_image_target_accepts_only_the_five_image_extensions', () => {
    expect(['a.png', 'b.JPG', 'c.jpeg', 'd.gif', 'e.webp'].map(isImageTarget)).toEqual([true, true, true, true, true])
    expect(['a.svg', 'note', 'doc.pdf', 'board.canvas', '.png'].map(isImageTarget)).toEqual([
      false,
      false,
      false,
      false,
      false,
    ])
  })

  it('test_callout_marker_reports_length_and_unknown_type_as_note', () => {
    expect(matchCalloutMarker('[!Custom]+ Title')).toEqual({
      type: 'custom',
      canonical: 'note',
      fold: '+',
      length: 11,
    })
    expect(matchCalloutMarker('text [!note]')).toBeNull()
    expect(canonicalCallout('FAQ')).toBe('question')
  })

  it('test_extract_wikilinks_ignores_unclosed_fence_and_double_backtick_code', () => {
    expect(extractWikilinks('``a [[x]] ` b`` [[y]]\n```\n[[z]]')).toEqual([
      { embed: false, target: 'y', subpath: null, display: null },
    ])
  })
})
