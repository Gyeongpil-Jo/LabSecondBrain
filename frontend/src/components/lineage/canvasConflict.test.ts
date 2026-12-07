import {
  compareElements,
  conflictCounts,
  conflictCurrent,
  jsonEqual,
  violationsOf,
} from '@/components/lineage/canvasConflict'
import type { CanvasDocument } from '@/lib/canvasFlow'

describe('canvas conflict helpers', () => {
  it('test_json_equal_ignores_key_order_but_not_array_order', () => {
    expect(jsonEqual({ a: 1, b: [1, { c: 2, d: 3 }] }, { b: [1, { d: 3, c: 2 }], a: 1 })).toBe(true)
    expect(jsonEqual([1, 2], [2, 1])).toBe(false)
    expect(jsonEqual({ a: 1 }, { a: 1, b: undefined })).toBe(false)
    expect(jsonEqual(true, 1)).toBe(false)
  })

  it('test_conflict_counts_added_removed_and_changed_by_id', () => {
    const mine = {
      nodes: [
        { id: 'a', x: 1 },
        { id: 'b', x: 2 },
        { id: 'new', x: 3 },
      ],
      edges: [{ id: 'e', fromNode: 'a', toNode: 'b' }],
    }
    const disk = {
      nodes: [
        { x: 1, id: 'a' },
        { id: 'b', x: 99 },
        { id: 'gone', x: 0 },
        { id: 'gone2', x: 0 },
      ],
    }
    expect(conflictCounts(mine as CanvasDocument, disk as CanvasDocument)).toEqual({
      nodes: { added: 1, removed: 2, changed: 1 },
      edges: { added: 1, removed: 0, changed: 0 },
    })
    expect(compareElements(undefined, undefined)).toEqual({ added: 0, removed: 0, changed: 0 })
  })

  it('test_conflict_details_and_violations_are_read_defensively', () => {
    expect(conflictCurrent({ current: { sha256: 'x', document: { nodes: [] } } })).toEqual({
      sha256: 'x',
      document: { nodes: [] },
    })
    expect(conflictCurrent({ current: null })).toBeNull()
    expect(conflictCurrent(null)).toBeNull()
    const violation = {
      code: 'dangling_edge',
      scope: 'edge',
      element_id: 'e',
      key: null,
      value: null,
      message: 'x',
    }
    expect(violationsOf({ violations: [violation, 3] })).toEqual([violation])
    expect(violationsOf(null)).toEqual([])
  })
})
