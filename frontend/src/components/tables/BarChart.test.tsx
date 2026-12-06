import { render, screen } from '@testing-library/react'
import type { PresetColumn } from '@/api/types'
import { BAR_CHART_MAX_CATEGORIES, BarChart, barChartData } from '@/components/tables/BarChart'

const columns: PresetColumn[] = [
  { key: 'technique', label: 'technique', type: 'text', note: false },
  { key: 'measurements', label: 'measurements', type: 'number', note: false },
]

describe('BarChart', () => {
  it('test_bar_chart_data_takes_x_category_and_numeric_y', () => {
    const data = barChartData(
      columns,
      [
        ['Raman', 12],
        ['PL', 3.5],
        ['AFM', null],
        [{ name: 'XRD', path: null }, 2],
      ],
      'technique',
      'measurements',
    )
    expect(data).toEqual([
      { label: 'Raman', value: 12 },
      { label: 'PL', value: 3.5 },
      { label: 'XRD', value: 2 },
    ])
    expect(barChartData(columns, [['Raman', 1]], 'missing', 'measurements')).toEqual([])
  })

  it('test_bar_chart_draws_one_bar_per_category_with_its_value', () => {
    render(
      <BarChart
        label="measurements by technique"
        data={[
          { label: 'Raman', value: 12 },
          { label: 'PL', value: 3 },
        ]}
      />,
    )
    const chart = screen.getByRole('img', { name: 'measurements by technique' })
    const bars = chart.querySelectorAll('rect.bar')
    expect(bars).toHaveLength(2)
    expect(Number(bars[0]?.getAttribute('width'))).toBeGreaterThan(Number(bars[1]?.getAttribute('width')))
    expect(chart).toHaveTextContent('Raman')
    expect(chart).toHaveTextContent('12')
    expect(chart).toHaveTextContent('3')
    expect(chart.innerHTML).not.toMatch(/#[0-9a-f]{3,6}|rgb\(/i)
  })

  it('test_bar_chart_over_fifty_categories_draws_nothing', () => {
    const data = Array.from({ length: BAR_CHART_MAX_CATEGORIES + 1 }, (_, index) => ({
      label: `c${index}`,
      value: index,
    }))
    const { container } = render(<BarChart label="too many" data={data} />)
    expect(container).toBeEmptyDOMElement()
  })
})
