import { DIFF_MAX_LINES, diffLines, exceedsDiffLimit, splitLines, type DiffHunk } from '@/lib/diff'

function render(hunks: DiffHunk[]): string[] {
  const prefix = { equal: ' ', add: '+', remove: '-' } as const
  return hunks.flatMap((hunk) => hunk.lines.map((line) => `${prefix[hunk.op]}${line}`))
}

describe('splitLines', () => {
  it('test_split_lines_trailing_newline_not_an_extra_line', () => {
    expect(splitLines('a\nb\n')).toEqual(['a', 'b'])
    expect(splitLines('a\r\nb')).toEqual(['a', 'b'])
    expect(splitLines('')).toEqual([])
  })
})

describe('diffLines', () => {
  it('test_diff_identical_texts_single_equal_hunk', () => {
    expect(diffLines('a\nb', 'a\nb')).toEqual([{ op: 'equal', lines: ['a', 'b'], oldStart: 1, newStart: 1 }])
  })

  it('test_diff_both_empty_no_hunks', () => {
    expect(diffLines('', '')).toEqual([])
  })

  it('test_diff_changed_middle_line_remove_then_add', () => {
    const hunks = diffLines('a\nb\nc', 'a\nx\nc')
    expect(render(hunks)).toEqual([' a', '-b', '+x', ' c'])
    expect(hunks[1]).toEqual({ op: 'remove', lines: ['b'], oldStart: 2, newStart: 2 })
    expect(hunks[2]).toEqual({ op: 'add', lines: ['x'], oldStart: 3, newStart: 2 })
  })

  it('test_diff_insert_and_delete_keep_longest_common_subsequence', () => {
    const before = ['title', 'one', 'two', 'three', 'four'].join('\n')
    const after = ['title', 'zero', 'one', 'three', 'four', 'five'].join('\n')
    expect(render(diffLines(before, after))).toEqual([' title', '+zero', ' one', '-two', ' three', ' four', '+five'])
  })

  it('test_diff_from_empty_all_added', () => {
    expect(diffLines('', 'a\nb')).toEqual([{ op: 'add', lines: ['a', 'b'], oldStart: 1, newStart: 1 }])
  })

  it('test_diff_reconstructs_both_sides', () => {
    const before = 'k\na\nb\nc\na\nb\nb\na'
    const after = 'c\nb\na\nb\na\nc'
    const hunks = diffLines(before, after)
    const old = hunks.filter((h) => h.op !== 'add').flatMap((h) => h.lines)
    const next = hunks.filter((h) => h.op !== 'remove').flatMap((h) => h.lines)
    expect(old).toEqual(splitLines(before))
    expect(next).toEqual(splitLines(after))
    // Myers' classic example: the LCS has length 4 once the extra first line is skipped.
    expect(hunks.filter((h) => h.op === 'equal').flatMap((h) => h.lines)).toHaveLength(4)
  })

  it('test_diff_limit_flags_texts_over_max_lines', () => {
    const big = Array.from({ length: DIFF_MAX_LINES + 1 }, (_, i) => `l${i}`).join('\n')
    expect(exceedsDiffLimit(big, 'x')).toBe(true)
    expect(exceedsDiffLimit('x', 'y')).toBe(false)
  })
})
