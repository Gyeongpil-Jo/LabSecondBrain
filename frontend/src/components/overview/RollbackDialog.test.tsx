import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { RollbackResult } from '@/api/types'
import { RollbackDialog } from '@/components/overview/RollbackDialog'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { ModalHost } from '@/components/shell/ModalHost'
import { initUi, setUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

function result(overrides: Partial<RollbackResult> = {}): RollbackResult {
  return {
    batch_id: 'batch-9',
    commit: null,
    reverted: ['20_Measurements/R-01.md'],
    skipped: [{ path: '20_Measurements/R-02.md', reason: 'already_reverted' }],
    conflicts: [{ path: '20_Measurements/R-03.md', reason: 'modified_after_batch' }],
    ...overrides,
  }
}

function renderDialog(onClose = vi.fn()) {
  const client = createTestQueryClient()
  seedShell(client)
  renderWithProviders(<RollbackDialog batchId="batch-9" onClose={onClose} />, { client })
  return onClose
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('RollbackDialog', () => {
  it('test_rollback_shows_preview_then_runs_only_after_confirmation', async () => {
    const api = mockApi({
      'GET /api/git/rollback/preview': json(result()),
      'POST /api/git/rollback': json(result({ commit: 'abc1234' })),
    })
    renderDialog()
    expect(await screen.findByText('20_Measurements/R-01.md')).toBeInTheDocument()
    expect(screen.getByText('The file is already back to its earlier content.')).toBeInTheDocument()
    expect(screen.getByText('The file was changed after the batch.')).toBeInTheDocument()
    expect(api.last('GET /api/git/rollback/preview')?.query.get('batch_id')).toBe('batch-9')
    expect(api.calls('POST /api/git/rollback')).toHaveLength(0)

    await userEvent.click(screen.getByRole('button', { name: 'Roll back' }))
    expect(await screen.findByRole('dialog', { name: 'Rollback done' })).toBeInTheDocument()
    expect(screen.getByText('Commit abc1234')).toBeInTheDocument()
    expect(api.last('POST /api/git/rollback')?.body).toEqual({ batch_id: 'batch-9' })
    expect(api.calls('POST /api/git/rollback')).toHaveLength(1)
  })

  it('test_rollback_with_nothing_to_revert_keeps_confirm_disabled', async () => {
    mockApi({ 'GET /api/git/rollback/preview': json(result({ reverted: [] })) })
    renderDialog()
    expect(await screen.findByText('Nothing would be reverted.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Roll back' })).toBeDisabled()
  })

  it('test_rollback_not_applicable_shows_error', async () => {
    mockApi({ 'GET /api/git/rollback/preview': envelope(409, 'rollback_not_applicable') })
    renderDialog()
    expect(await screen.findByText('This batch cannot be rolled back.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Roll back' })).toBeDisabled()
  })

  it('test_modal_host_opens_rollback_preview_from_ui_state', async () => {
    mockApi({ 'GET /api/git/rollback/preview': json(result()) })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<ModalHost />, { client })
    setUi({ modal: { kind: 'rollbackPreview', batchId: 'batch-9' } })
    expect(await screen.findByRole('dialog', { name: 'Roll back a batch' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})
