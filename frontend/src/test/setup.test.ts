// The shared jsdom stubs of 06 10.2 (src/test/setup.ts); test files do not repeat them.

describe('test setup', () => {
  it('test_jsdom_svg_get_bbox_stub_returns_empty_box', () => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'text')
    expect(svg.getBBox()).toMatchObject({ x: 0, y: 0, width: 0, height: 0 })
  })

  it('test_jsdom_range_rect_stubs_return_empty_geometry', () => {
    const range = document.createRange()
    expect(range.getClientRects()).toHaveLength(0)
    expect(range.getClientRects().item(0)).toBeNull()
    expect(range.getBoundingClientRect()).toMatchObject({ x: 0, y: 0, width: 0, height: 0 })
  })
})
