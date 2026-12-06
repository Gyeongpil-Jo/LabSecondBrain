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
