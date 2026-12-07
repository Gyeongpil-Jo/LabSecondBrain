// Test fixtures for the Lineage screen. Imported only by tests, so it never reaches the bundle.

import type { CanvasDoc, LineageGraph } from '@/api/types'

export function lineageGraphFixture(): LineageGraph {
  return {
    profile_id: 'computational-sim',
    columns: [
      { type: 'sim_protocol', label: { ko: '시뮬레이션 프로토콜', en: 'Simulation protocol' } },
      { type: 'system', label: { ko: '계', en: 'System' } },
      { type: 'sim_run', label: { ko: '시뮬레이션 런', en: 'Simulation run' } },
    ],
    nodes: [
      {
        path: '16_Sim_Protocols/SPR-npt298-v1.md',
        name: 'SPR-npt298-v1',
        type: 'sim_protocol',
        title: 'NPT 298 K protocol',
        status: null,
        color: null,
        column: 0,
      },
      {
        path: '17_Systems/SYS-001.md',
        name: 'SYS-001',
        type: 'system',
        title: 'apoE2–FH in CHARMM36m',
        status: 'in_use',
        color: '5',
        column: 1,
      },
      {
        path: '25_Sim_Runs/SIM-261112-01.md',
        name: 'SIM-261112-01',
        type: 'sim_run',
        title: 'CHARMM36m run',
        status: 'processed',
        color: '4',
        column: 2,
      },
      {
        path: '25_Sim_Runs/SIM-261113-01.md',
        name: 'SIM-261113-01',
        type: 'sim_run',
        title: 'CHARMM36m repeat',
        status: 'raw',
        color: null,
        column: 2,
      },
    ],
    edges: [
      { source: '16_Sim_Protocols/SPR-npt298-v1.md', target: '17_Systems/SYS-001.md', field: 'protocol' },
      { source: '17_Systems/SYS-001.md', target: '25_Sim_Runs/SIM-261112-01.md', field: 'input' },
      { source: '17_Systems/SYS-001.md', target: '25_Sim_Runs/SIM-261113-01.md', field: 'input' },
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
        { id: 'g1', type: 'group', x: -20, y: -20, width: 700, height: 400, label: 'Systems' },
        { id: 't1', type: 'text', text: 'Plan text with **bold**', x: 0, y: 0, width: 250, height: 60 },
        {
          id: 'f1',
          type: 'file',
          file: '16_Sim_Protocols/SPR-npt298-v1.md',
          x: 300,
          y: 0,
          width: 300,
          height: 200,
          color: '4',
        },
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
      '16_Sim_Protocols/SPR-npt298-v1.md': {
        path: '16_Sim_Protocols/SPR-npt298-v1.md',
        kind: 'note',
        title: 'NPT 298 K protocol',
        type: 'sim_protocol',
      },
      '_attachments/plot.png': { path: '_attachments/plot.png', kind: 'image', title: null, type: null },
      'gone.md': { path: null, kind: 'missing', title: null, type: null },
    },
    ...overrides,
  }
}
