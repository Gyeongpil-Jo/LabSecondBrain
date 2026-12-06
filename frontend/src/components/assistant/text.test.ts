import { sliceSlideSection, wikilinkTargets } from '@/components/assistant/text'

const IMPORT_NOTE = [
  '---',
  'type: ppt_import',
  '---',
  '# Deck',
  '',
  '## Slide 01',
  '',
  '### 텍스트',
  '',
  '```text',
  'first slide',
  '```',
  '',
  '## Slide 07',
  '',
  '```text',
  'seventh slide',
  '## Slide 7 is not a heading',
  '```',
  '',
  '## Slide 100',
  'hundredth',
].join('\n')

describe('sliceSlideSection', () => {
  it('test_slide_section_matches_number_with_two_or_more_digits', () => {
    expect(sliceSlideSection(IMPORT_NOTE, 1)).toBe('## Slide 01\n\n### 텍스트\n\n```text\nfirst slide\n```')
    expect(sliceSlideSection(IMPORT_NOTE, 7)).toBe(
      '## Slide 07\n\n```text\nseventh slide\n## Slide 7 is not a heading\n```',
    )
    expect(sliceSlideSection(IMPORT_NOTE, 100)).toBe('## Slide 100\nhundredth')
  })

  it('test_slide_section_missing_number_gives_null', () => {
    expect(sliceSlideSection(IMPORT_NOTE, 2)).toBeNull()
    expect(sliceSlideSection('## Slide 2\ntext', 2)).toBeNull()
  })

  it('test_slide_section_heading_inside_indented_or_longer_fence_is_text', () => {
    // CommonMark fences (lib/streaming.ts fenceStep): up to three spaces of indent, and a fence
    // closes only with a run of the same character at least as long as the opening one.
    const note = [
      '## Slide 01',
      '  ````text',
      '## Slide 02',
      '```',
      '## Slide 03',
      '  ````',
      '## Slide 04',
      'four',
    ].join('\n')
    expect(sliceSlideSection(note, 1)).toBe('## Slide 01\n  ````text\n## Slide 02\n```\n## Slide 03\n  ````')
    expect(sliceSlideSection(note, 2)).toBeNull()
    expect(sliceSlideSection(note, 4)).toBe('## Slide 04\nfour')
  })

  it('test_slide_section_backtick_info_with_backtick_opens_no_fence', () => {
    // A backtick fence whose info string has a backtick is not a fence, so the next heading counts.
    const note = ['## Slide 01', '``` a`b', '## Slide 02', 'two'].join('\n')
    expect(sliceSlideSection(note, 1)).toBe('## Slide 01\n``` a`b')
    expect(sliceSlideSection(note, 2)).toBe('## Slide 02\ntwo')
  })

  it('test_slide_section_reads_crlf_text', () => {
    expect(sliceSlideSection('## Slide 03\r\nthree\r\n## Slide 04\r\nfour', 3)).toBe('## Slide 03\nthree')
  })
})

describe('wikilinkTargets', () => {
  it('test_wikilink_targets_are_distinct_and_drop_alias_heading_and_embeds', () => {
    expect(wikilinkTargets('See [[A|alias]], [[A#Intro]], [[B]], ![[pic.png]] and [[ ]] or [[#Local]].')).toEqual([
      'A',
      'B',
    ])
  })
})
