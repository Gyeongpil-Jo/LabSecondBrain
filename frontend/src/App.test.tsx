import { render, screen } from '@testing-library/react'
import { App } from '@/App'

describe('App', () => {
  it('test_placeholder_rendered_shows_app_name', () => {
    render(<App />)
    expect(screen.getByRole('heading', { name: 'Lab Second Brain' })).toBeInTheDocument()
  })
})
