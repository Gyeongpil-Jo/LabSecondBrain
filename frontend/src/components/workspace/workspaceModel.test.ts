import type { Backlink, TreeFile } from '@/api/types'
import { buildTree, groupBacklinks, parseFilterValue, splitSnippet } from '@/components/workspace/workspaceModel'

function file(path: string): TreeFile {
  const name = path.slice(path.lastIndexOf('/') + 1)
  return {
    path,
    name: name.replace(/\.[^.]+$/, ''),
    ext: name.slice(name.lastIndexOf('.') + 1),
    type: null,
    title: name,
    mtime: '2026-12-06T09:00:00+09:00',
    size: 1,
    generated_by: null,
    fm_state: 'ok',
  }
}

function backlink(kind: Backlink['kind'], field: string | null, name: string): Backlink {
  return { name, path: `${name}.md`, title: name, type: null, field, kind, line: 1 }
}

describe('workspaceModel', () => {
  it('test_tree_nests_folders_and_sorts_names_numerically', () => {
    const tree = buildTree(['B', 'A/Sub'], [file('A/Sub/n10.md'), file('A/Sub/n2.md'), file('root.md'), file('C/x.md')])
    expect(tree.folders.map((folder) => folder.name)).toEqual(['A', 'B', 'C'])
    expect(tree.files.map((item) => item.path)).toEqual(['root.md'])
    const sub = tree.folders[0]?.folders[0]
    expect(sub?.path).toBe('A/Sub')
    expect(sub?.files.map((item) => item.path)).toEqual(['A/Sub/n2.md', 'A/Sub/n10.md'])
  })

  it('test_snippet_markers_become_marked_parts', () => {
    expect(splitSnippet('a hit b two')).toEqual([
      { text: 'a ', mark: false },
      { text: 'hit', mark: true },
      { text: ' b ', mark: false },
      { text: 'two', mark: true },
    ])
    expect(splitSnippet('<b>plain</b>')).toEqual([{ text: '<b>plain</b>', mark: false }])
    expect(splitSnippet('open end')).toEqual([
      { text: 'open ', mark: false },
      { text: 'end', mark: true },
    ])
  })

  it('test_filter_value_keeps_numbers_and_booleans', () => {
    expect(parseFilterValue('1.5e-3')).toBe(0.0015)
    expect(parseFilterValue('true')).toBe(true)
    expect(parseFilterValue('007')).toBe('007')
    expect(parseFilterValue('fabricated')).toBe('fabricated')
  })

  it('test_backlinks_grouped_by_kind_then_field', () => {
    const groups = groupBacklinks([
      backlink('body', null, 'b1'),
      backlink('property', 'sample', 'p1'),
      backlink('embed', null, 'e1'),
      backlink('property', 'device', 'p2'),
      backlink('property', 'sample', 'p3'),
    ])
    expect(groups.map((group) => [group.kind, group.field, group.items.map((item) => item.name)])).toEqual([
      ['property', 'device', ['p2']],
      ['property', 'sample', ['p1', 'p3']],
      ['body', null, ['b1']],
      ['embed', null, ['e1']],
    ])
  })
})
