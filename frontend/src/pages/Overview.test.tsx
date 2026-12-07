import { screen } from '@testing-library/react'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { Component as Overview } from '@/pages/Overview'
import { envelope, json, mockApi } from '@/test/api'

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Overview page', () => {
  it('test_overview_renders_areas_and_keeps_working_when_one_fails', async () => {
    mockApi({
      'GET /api/audit/summary': envelope(500, 'internal'),
      'GET /api/audit/reports': json({ items: [] }),
      'GET /api/profiles/:id': json({ id: 'computational-sim', profile: null }),
      'GET /api/git/snapshots': json({ items: [] }),
      'GET /api/notifications': json({ items: [] }),
    })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<Overview />, { client })
    expect(screen.getByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument()
    expect(await screen.findByText('Internal error. Check the server log.')).toBeInTheDocument()
    expect(await screen.findByText('No snapshots yet.')).toBeInTheDocument()
    expect(await screen.findByText('No audit reports yet.')).toBeInTheDocument()
    expect(await screen.findByText('No open notifications.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run the vault audit' })).toBeEnabled()
  })
})
