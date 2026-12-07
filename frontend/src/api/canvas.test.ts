import { createCanvas, exportLineageCanvas, getCanvas, listCanvases, saveCanvas } from '@/api/canvas'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)
const PATH = '90_Dashboards/Board.canvas'
const DOCUMENT = { nodes: [{ id: 'n1', type: 'text', text: 'x', x: 0, y: 0, width: 10, height: 10 }], edges: [] }

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'list_canvases_calls_canvas', route: 'GET /api/canvas', call: () => listCanvases() },
  { name: 'get_canvas_sends_path', route: 'GET /api/canvas/file', call: () => getCanvas(PATH), query: { path: PATH } },
  {
    name: 'save_canvas_puts_document_with_if_match',
    route: 'PUT /api/canvas/file',
    call: () => saveCanvas(PATH, DOCUMENT, SHA),
    query: { path: PATH },
    body: { document: DOCUMENT },
    ifMatch: SHA,
  },
  {
    name: 'create_canvas_posts_path_and_document',
    route: 'POST /api/canvas',
    call: () => createCanvas({ path: PATH, document: DOCUMENT }),
    body: { path: PATH, document: DOCUMENT },
  },
  {
    name: 'export_lineage_canvas_posts_filter_and_positions',
    route: 'POST /api/canvas/export-lineage',
    call: () =>
      exportLineageCanvas({
        filter: { types: ['system'] },
        positions: { 'a.md': { x: 0, y: 0, width: 320, height: 140 } },
      }),
    body: { filter: { types: ['system'] }, positions: { 'a.md': { x: 0, y: 0, width: 320, height: 140 } } },
  },
]

describe('canvas api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
