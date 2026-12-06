// Test fixtures for the Lineage screen. Imported only by tests, so it never reaches the bundle.

import type { CanvasDoc, LineageGraph } from '@/api/types'

export function lineageGraphFixture(): LineageGraph {
  return {
    profile_id: 'device-lineage-eln',
    columns: [
      { type: 'flake', label: { ko: '플레이크', en: 'Flake' } },
      { type: 'stack', label: { ko: '스택', en: 'Stack' } },
      { type: 'device', label: { ko: '소자', en: 'Device' } },
    ],
    nodes: [
      { path: 'flakes/F1.md', name: 'F1', type: 'flake', title: 'hBN flake 1', status: null, color: null, column: 0 },
      { path: 'stacks/S1.md', name: 'S1', type: 'stack', title: 'Stack one', status: 'bonded', color: '5', column: 1 },
      {
        path: 'devices/D1.md',
        name: 'D1',
        type: 'device',
        title: 'Device 1',
        status: 'measured',
        color: '4',
        column: 2,
      },
      { path: 'devices/D2.md', name: 'D2', type: 'device', title: 'Device 2', status: 'dead', color: null, column: 2 },
    ],
    edges: [
      { source: 'flakes/F1.md', target: 'stacks/S1.md', field: 'flakes' },
      { source: 'stacks/S1.md', target: 'devices/D1.md', field: 'stack' },
      { source: 'stacks/S1.md', target: 'devices/D2.md', field: 'stack' },
    ],
    missing: [],
    truncated: false,
  }
}

export const CANVAS_SHA = 'a'.repeat(64)
export const CANVAS_SHA_2 = 'b'.repeat(64)

export function canvasDocFixture(overrides: Partial<CanvasDoc> = {}): CanvasDoc {
  return {
    path: 'Dashboards/board.canvas',
    sha256: CANVAS_SHA,
    mtime: '2026-12-06T10:00:00Z',
    document: {
      nodes: [
        { id: 'g1', type: 'group', x: -20, y: -20, width: 700, height: 400, label: 'Samples' },
        { id: 't1', type: 'text', text: 'Plan text with **bold**', x: 0, y: 0, width: 250, height: 60 },
        { id: 'f1', type: 'file', file: 'flakes/F1.md', x: 300, y: 0, width: 300, height: 200, color: '4' },
        { id: 'f2', type: 'file', file: '_attachments/plot.png', x: 0, y: 100, width: 200, height: 200 },
        { id: 'f3', type: 'file', file: 'gone.md', x: 800, y: 0, width: 200, height: 100 },
        { id: 'l1', type: 'link', url: 'https://example.org/paper', x: 800, y: 200, width: 300, height: 100 },
        { id: 'u1', type: 'portal', x: 800, y: 400, width: 100, height: 100, portalFile: 'x.canvas' },
      ],
      edges: [{ id: 'e1', fromNode: 't1', toNode: 'f1', label: 'source' }],
      metadata: { version: '1.0-1.0' },
    },
    warnings: [],
    files: {
      'flakes/F1.md': { path: 'flakes/F1.md', kind: 'note', title: 'hBN flake 1', type: 'flake' },
      '_attachments/plot.png': { path: '_attachments/plot.png', kind: 'image', title: null, type: null },
      'gone.md': { path: null, kind: 'missing', title: null, type: null },
    },
    ...overrides,
  }
}
