import { render, screen } from '@testing-library/react'
import { presetColor, StatusBadge } from '@/components/common/StatusBadge'

describe('StatusBadge', () => {
  it('test_status_badge_preset_color_sets_data_color_and_canvas_classes', () => {
    render(<StatusBadge status="dead" color="1" />)
    const badge = screen.getByText('dead')
    expect(badge).toHaveAttribute('data-testid', 'status-badge')
    expect(badge).toHaveAttribute('data-color', '1')
    expect(badge.className).toContain('border-canvas-1')
  })

  it('test_status_badge_without_preset_color_is_neutral', () => {
    render(
      <>
        <StatusBadge status="in_use" color={null} />
        <StatusBadge status="prepared" color="#ff0000" />
        <StatusBadge status="raw" />
      </>,
    )
    for (const status of ['in_use', 'prepared', 'raw']) {
      const badge = screen.getByText(status)
      expect(badge).not.toHaveAttribute('data-color')
      expect(badge.className).toContain('border-border')
    }
  })

  it('test_status_badge_empty_status_draws_empty_label_or_nothing', () => {
    const { container, rerender } = render(<StatusBadge status={null} color="4" />)
    expect(container).toBeEmptyDOMElement()
    rerender(<StatusBadge status="" color="4" emptyLabel="No status" />)
    expect(screen.getByText('No status')).not.toHaveAttribute('data-testid')
  })

  it('test_preset_color_accepts_only_canvas_presets', () => {
    expect(['1', '6', '7', '#ff0000', null, undefined, ''].map(presetColor)).toEqual([
      '1',
      '6',
      null,
      null,
      null,
      null,
      null,
    ])
  })
})
