// @vitest-environment node

import { applyNodeChanges } from '@xyflow/react'
import {
  autoSides,
  canvasToFlow,
  containedIds,
  cssColor,
  flowToCanvas,
  moveGroup,
  newCanvasId,
  refreshAutoSides,
  restyleEdge,
  withKey,
  type CanvasDocument,
  type CanvasEdge,
  type CanvasNode,
  type FlowNode,
} from '@/lib/canvasFlow'
import { loadShared, loadSharedJson } from '@/test/shared'

type Cases = { valid: Record<string, CanvasDocument>; invalid: Record<string, CanvasDocument> }

const SAMPLE_PATH = 'canvas/official-sample.canvas'

function sample(): CanvasDocument {
  return JSON.parse(loadShared(SAMPLE_PATH)) as CanvasDocument
}

function nodesOf(doc: CanvasDocument): CanvasNode[] {
  return (doc.nodes ?? []) as CanvasNode[]
}

function edgesOf(doc: CanvasDocument): CanvasEdge[] {
  return (doc.edges ?? []) as CanvasEdge[]
}

/** Moves one node the way React Flow does during a drag (fractional position). */
function drag(nodes: FlowNode[], id: string, position: { x: number; y: number }): FlowNode[] {
  return applyNodeChanges([{ id, type: 'position', position, dragging: false }], nodes)
}

function expectRoundTrip(name: string, doc: CanvasDocument): void {
  const out = flowToCanvas(doc, ...canvasToFlow(doc))
  expect(out, name).toStrictEqual(doc)
  expect(JSON.stringify(out), name).toBe(JSON.stringify(doc))
  nodesOf(out).forEach((node, i) => expect(node, `${name} node ${i}`).toBe(nodesOf(doc)[i]))
  edgesOf(out).forEach((edge, i) => expect(edge, `${name} edge ${i}`).toBe(edgesOf(doc)[i]))
}

describe('canvas shared vectors (06 10.3)', () => {
  it('test_canvas_shared_vectors_roundtrip_deep_equal_and_reuse_objects', () => {
    const cases = loadSharedJson<Cases>('canvas/canvas_cases.json')
    expect(Object.keys(cases.valid).length).toBeGreaterThan(0)
    for (const [name, doc] of Object.entries(cases.valid)) expectRoundTrip(name, doc)
    expectRoundTrip('official-sample', sample())
  })

  it('test_canvas_invalid_vectors_roundtrip_without_repair', () => {
    // Read is lenient (05 5.1): pre-existing violations are carried, never repaired on save.
    const cases = loadSharedJson<Cases>('canvas/canvas_cases.json')
    for (const [name, doc] of Object.entries(cases.invalid)) {
      if (!isCanvasShaped(doc)) continue
      expectRoundTrip(name, doc)
    }
  })
})

/** The invalid cases that still parse as a document (top-level object, nodes/edges arrays of objects). */
function isCanvasShaped(doc: unknown): doc is CanvasDocument {
  if (typeof doc !== 'object' || doc === null || Array.isArray(doc)) return false
  const record = doc as Record<string, unknown>
  return ['nodes', 'edges'].every((key) => {
    const list = record[key]
    if (list === undefined) return true
    return (
      Array.isArray(list) && list.every((item) => typeof item === 'object' && item !== null && !Array.isArray(item))
    )
  })
}

describe('canvasToFlow and flowToCanvas', () => {
  it('test_canvas_roundtrip_reuses_untouched_objects', () => {
    const doc = sample()
    const [nodes, edges] = canvasToFlow(doc)
    expect(nodes.map((node) => node.id)).toEqual(nodesOf(doc).map((node) => node.id))
    expect(nodes[0]).toMatchObject({ type: 'canvas-group', position: { x: -300, y: -460 }, width: 610, height: 200 })
    expect(nodes.every((node) => node.parentId === undefined)).toBe(true)
    nodes.forEach((node, i) => {
      expect(node.data.canvas).toBe(nodesOf(doc)[i])
      expect(node.data.canvasIndex).toBe(i)
    })
    const moved = drag(nodes, '0ba565e7f30e0652', { x: 420.4, y: -380.6 })
    const out = flowToCanvas(doc, moved, edges)
    const same = nodesOf(out).filter((node, i) => node === nodesOf(doc)[i])
    expect(same).toHaveLength(nodesOf(doc).length - 1)
    expect(edgesOf(out)[0]).toBe(edgesOf(doc)[0])
  })

  it('test_canvas_move_changes_only_x_and_y_as_integers', () => {
    const doc = sample()
    const [nodes, edges] = canvasToFlow(doc)
    const out = flowToCanvas(doc, drag(nodes, '0ba565e7f30e0652', { x: 420.4, y: -380.6 }), edges)
    const before = nodesOf(doc)[4]
    const after = nodesOf(out)[4]
    expect(after).not.toBe(before)
    expect(JSON.stringify(after)).toBe(
      '{"id":"0ba565e7f30e0652","type":"file","file":"spec/1.0.md","x":420,"y":-381,"width":400,"height":400}',
    )
    expect(Object.keys(after ?? {})).toEqual(Object.keys(before ?? {}))
    const resized = nodes.map((node) =>
      node.id === '59e896bc8da20699' ? { ...node, width: 180.6, height: 75.2 } : node,
    )
    expect(nodesOf(flowToCanvas(doc, resized, edges))[3]).toMatchObject({ width: 181, height: 75, x: 40, y: -440 })
  })

  it('test_canvas_unknown_type_and_keys_preserved', () => {
    const doc: CanvasDocument = {
      metadata: { version: '1.0-1.0' },
      nodes: [
        { id: 'p', type: 'portal', x: 1, y: 2, width: 3, height: 4, portalFile: 'x.canvas' },
        { id: 't', type: 'text', text: 'hi', x: 0, y: 0, width: 250, height: 60, styleAttributes: { a: 1 } },
      ],
      edges: [{ id: 'e', fromNode: 'p', toNode: 't', styleAttributes: { path: 'dotted' } }],
      zz: [1, 2],
    }
    const [nodes, edges] = canvasToFlow(doc)
    expect(nodes[0]?.type).toBe('canvas-unknown')
    expect(nodes[1]?.type).toBe('canvas-text')
    const moved = drag(nodes, 'p', { x: 10, y: 20 })
    const out = flowToCanvas(doc, moved, edges)
    expect(Object.keys(out)).toEqual(['metadata', 'nodes', 'edges', 'zz'])
    expect(out.metadata).toBe(doc.metadata)
    expect(nodesOf(out)[0]).toStrictEqual({
      id: 'p',
      type: 'portal',
      x: 10,
      y: 20,
      width: 3,
      height: 4,
      portalFile: 'x.canvas',
    })
    expect(nodesOf(out)[1]).toBe(nodesOf(doc)[1])
    expect(edgesOf(out)[0]).toBe(edgesOf(doc)[0])
  })

  it('test_canvas_defaults_not_materialised', () => {
    const doc: CanvasDocument = {
      edges: [],
      extra: true,
    }
    expect(flowToCanvas(doc, ...canvasToFlow(doc))).toStrictEqual({ edges: [], extra: true })
    expect(flowToCanvas({}, ...canvasToFlow({}))).toStrictEqual({})

    const group: CanvasDocument = {
      nodes: [
        { id: 'g', type: 'group', x: 0, y: 0, width: 400, height: 300, background: 'bg.png' },
        { id: 'a', type: 'text', text: '', x: 10, y: 10, width: 100, height: 50 },
        { id: 'b', type: 'text', text: '', x: 600, y: 10, width: 100, height: 50 },
      ],
      edges: [{ id: 'e', fromNode: 'a', toNode: 'b' }],
    }
    const [nodes, edges] = canvasToFlow(group)
    const out = flowToCanvas(group, drag(nodes, 'g', { x: 5, y: 5 }), edges)
    expect(nodesOf(out)[0]).toStrictEqual({
      id: 'g',
      type: 'group',
      x: 5,
      y: 5,
      width: 400,
      height: 300,
      background: 'bg.png',
    })
    expect(edgesOf(out)[0]).toStrictEqual({ id: 'e', fromNode: 'a', toNode: 'b' })

    // A new node added to a document without `nodes` gets the key, and only that key.
    const canvas: CanvasNode = { id: newCanvasId(), type: 'text', text: 'new', x: 0, y: 0, width: 250, height: 60 }
    const added: FlowNode = {
      id: canvas.id,
      type: 'canvas-text',
      position: { x: 10.4, y: 20 },
      width: 250,
      height: 60,
      data: { canvas, canvasIndex: -1 },
    }
    const fresh = flowToCanvas({ edges: [] }, [added], [])
    expect(Object.keys(fresh)).toEqual(['edges', 'nodes'])
    expect(nodesOf(fresh)[0]).toStrictEqual({ ...canvas, x: 10, y: 20 })
  })

  it('test_canvas_edge_without_sides_draws_but_saves_no_sides', () => {
    const doc: CanvasDocument = {
      nodes: [
        { id: 'a', type: 'text', text: '', x: 0, y: 0, width: 100, height: 50 },
        { id: 'b', type: 'text', text: '', x: 400, y: 0, width: 100, height: 50 },
        { id: 'c', type: 'text', text: '', x: 0, y: 400, width: 100, height: 50 },
      ],
      edges: [
        { id: 'e1', fromNode: 'a', fromSide: 'bottom', toNode: 'b', toSide: 'top' },
        { id: 'e2', fromNode: 'a', toNode: 'b' },
        { id: 'e3', fromNode: 'a', toNode: 'c', fromEnd: 'arrow', toEnd: 'none', color: '4', label: 'L' },
        { id: 'e4', fromNode: 'b', toNode: 'a', color: '#FF0000' },
      ],
    }
    const [nodes, edges] = canvasToFlow(doc)
    const [e1, e2, e3, e4] = edges
    expect([e1?.source, e1?.sourceHandle, e1?.target, e1?.targetHandle]).toEqual(['a', 'bottom', 'b', 'top'])
    expect(e1?.markerStart).toBeUndefined()
    expect(e1?.markerEnd).toEqual({ type: 'arrowclosed' })
    expect([e2?.sourceHandle, e2?.targetHandle]).toEqual(['right', 'left'])
    expect(e2?.data).toMatchObject({ autoFromSide: 'right', autoToSide: 'left' })
    expect([e3?.sourceHandle, e3?.targetHandle]).toEqual(['bottom', 'top'])
    expect(e3?.markerStart).toEqual({ type: 'arrowclosed', color: 'var(--canvas-color-4)' })
    expect(e3?.markerEnd).toBeUndefined()
    expect(e3?.label).toBe('L')
    expect(e3?.style).toEqual({ stroke: 'var(--canvas-color-4)' })
    expect(e4?.style).toEqual({ stroke: '#FF0000' })
    expect([e4?.sourceHandle, e4?.targetHandle]).toEqual(['left', 'right'])

    // Moving b below a changes the drawn sides of e2 but writes none of them.
    const moved = drag(nodes, 'b', { x: 0, y: 800 })
    const redrawn = refreshAutoSides(moved, edges)
    expect([redrawn[1]?.sourceHandle, redrawn[1]?.targetHandle]).toEqual(['bottom', 'top'])
    expect(redrawn[0]).toBe(edges[0])
    const out = flowToCanvas(doc, moved, redrawn)
    expect(edgesOf(out)).toStrictEqual(edgesOf(doc))
    edgesOf(out).forEach((edge, i) => expect(edge).toBe(edgesOf(doc)[i]))

    // A side the user picks is written; the other end stays side-less.
    const reconnected = redrawn.map((edge) =>
      edge.id === 'e2' ? { ...edge, sourceHandle: 'top', data: { ...edge.data!, autoFromSide: undefined } } : edge,
    )
    expect(JSON.stringify(edgesOf(flowToCanvas(doc, moved, reconnected))[1])).toBe(
      '{"id":"e2","fromNode":"a","toNode":"b","fromSide":"top"}',
    )
  })

  it('test_canvas_group_drag_moves_contained_nodes', () => {
    const doc = sample()
    const [nodes, edges] = canvasToFlow(doc)
    const group = nodes.find((node) => node.id === '754a8ef995f366bc')!
    const members = containedIds(group, nodes)
    expect(members).toEqual(['7efdbbe0c4742315', '59e896bc8da20699'])
    const out = flowToCanvas(doc, moveGroup(nodes, group.id, 100, 60, members), edges)
    const byId = new Map(nodesOf(out).map((node) => [node.id, node]))
    expect([byId.get('754a8ef995f366bc')?.x, byId.get('754a8ef995f366bc')?.y]).toEqual([-200, -400])
    expect([byId.get('7efdbbe0c4742315')?.x, byId.get('7efdbbe0c4742315')?.y]).toEqual([-180, -380])
    expect([byId.get('59e896bc8da20699')?.x, byId.get('59e896bc8da20699')?.y]).toEqual([140, -380])
    expect(byId.get('8132d4d894c80022')).toBe(nodesOf(doc)[1])
    expect(byId.get('0ba565e7f30e0652')).toBe(nodesOf(doc)[4])
    expect(edgesOf(out)[0]).toBe(edgesOf(doc)[0])
  })

  it('test_canvas_flow_array_order_is_saved_as_z_order', () => {
    const doc = sample()
    const [nodes, edges] = canvasToFlow(doc)
    const reordered = [...nodes.slice(1), ...nodes.slice(0, 1)]
    expect(nodesOf(flowToCanvas(doc, reordered, edges)).map((node) => node.id)).toEqual(
      reordered.map((node) => node.id),
    )
  })

  it('test_canvas_edited_text_and_removed_color_keep_key_order', () => {
    const doc: CanvasDocument = {
      nodes: [{ id: 'a', type: 'text', text: 'old', x: 0, y: 0, width: 100, height: 50, color: '2', z: 1 }],
    }
    const [nodes, edges] = canvasToFlow(doc)
    const original = nodes[0]!.data.canvas
    expect(withKey(original, 'text', 'old')).toBe(original)
    expect(withKey(original, 'missing', undefined)).toBe(original)
    const canvas = withKey(withKey(original, 'text', 'new'), 'color', undefined)
    const edited: FlowNode[] = [{ ...nodes[0]!, data: { ...nodes[0]!.data, canvas } }]
    expect(JSON.stringify(flowToCanvas(doc, edited, edges).nodes)).toBe(
      '[{"id":"a","type":"text","text":"new","x":0,"y":0,"width":100,"height":50,"z":1}]',
    )
  })

  it('test_canvas_restyled_edge_keeps_endpoints_and_writes_only_label', () => {
    const doc: CanvasDocument = {
      nodes: [
        { id: 'a', type: 'text', text: '', x: 0, y: 0, width: 100, height: 50 },
        { id: 'b', type: 'text', text: '', x: 400, y: 0, width: 100, height: 50 },
      ],
      edges: [{ id: 'e', fromNode: 'a', toNode: 'b', color: '3' }],
    }
    const [nodes, edges] = canvasToFlow(doc)
    const edge = edges[0]!
    const restyled = restyleEdge(edge, withKey(withKey(edge.data!.canvas, 'label', 'derived'), 'color', undefined))
    expect(restyled.label).toBe('derived')
    expect(restyled.style).toBeUndefined()
    expect(restyled.markerEnd).toEqual({ type: 'arrowclosed' })
    expect([restyled.sourceHandle, restyled.targetHandle]).toEqual(['right', 'left'])
    expect(JSON.stringify(edgesOf(flowToCanvas(doc, nodes, [restyled]))[0])).toBe(
      '{"id":"e","fromNode":"a","toNode":"b","label":"derived"}',
    )
  })
})

describe('canvas helpers', () => {
  it('test_canvas_css_color_maps_presets_and_passes_hex', () => {
    expect(['1', '2', '3', '4', '5', '6'].map((color) => cssColor(color))).toEqual(
      [1, 2, 3, 4, 5, 6].map((i) => `var(--canvas-color-${i})`),
    )
    expect(cssColor('#FF0000')).toBe('#FF0000')
    expect(cssColor('#ff0000')).toBe('#ff0000')
    expect(cssColor(undefined)).toBeUndefined()
    expect(cssColor('red; background: url(x)')).toBeUndefined()
    expect(cssColor(7)).toBeUndefined()
  })

  it('test_canvas_new_id_is_sixteen_hex_chars', () => {
    expect(newCanvasId()).toMatch(/^[0-9a-f]{16}$/)
    expect(newCanvasId()).not.toBe(newCanvasId())
  })

  it('test_canvas_auto_sides_follow_relative_position', () => {
    const box = (x: number, y: number): CanvasNode => ({ id: `${x},${y}`, type: 'text', x, y, width: 100, height: 50 })
    expect(autoSides(box(0, 0), box(400, 0))).toEqual(['right', 'left'])
    expect(autoSides(box(400, 0), box(0, 0))).toEqual(['left', 'right'])
    expect(autoSides(box(0, 0), box(0, 400))).toEqual(['bottom', 'top'])
    expect(autoSides(box(0, 400), box(0, 0))).toEqual(['top', 'bottom'])
  })

  it('test_canvas_invalid_side_is_drawn_auto_and_kept_on_save', () => {
    const doc: CanvasDocument = {
      nodes: [
        { id: 'a', type: 'text', text: '', x: 0, y: 0, width: 100, height: 50 },
        { id: 'b', type: 'text', text: '', x: 400, y: 0, width: 100, height: 50 },
      ],
      edges: [{ id: 'e', fromNode: 'a', fromSide: 'center', toNode: 'b' } as unknown as CanvasEdge],
    }
    const [nodes, edges] = canvasToFlow(doc)
    expect(edges[0]?.sourceHandle).toBe('right')
    const out = flowToCanvas(doc, nodes, edges)
    expect(edgesOf(out)[0]).toBe(edgesOf(doc)[0])
  })
})
