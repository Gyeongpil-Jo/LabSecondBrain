import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { SnapshotInfo } from '@/api/types'
import { canRollBack, patchLineTone, SnapshotList } from '@/components/overview/SnapshotList'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

function snapshot(overrides: Partial<SnapshotInfo> = {}): SnapshotInfo {
  return {
    sha: 'abc1234',
    committed_at: '2026-12-06T10:00:00+09:00',
    subject: 'analyze: SIM-261112-01',
    kind: 'agent',
    batch_id: 'batch-1',
    origin_detail: 'worker:analyzer',
    files_changed: 2,
    reverts: null,
    rolled_back: false,
    ...overrides,
  }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('SnapshotList', () => {
  it('test_snapshot_list_shows_rows_and_rollback_only_for_open_agent_batches', async () => {
    const api = mockApi({
      'GET /api/git/snapshots': json({
        items: [
          snapshot(),
          snapshot({ sha: 'def5678', subject: 'human save', kind: 'human', batch_id: 'b2' }),
          snapshot({ sha: '0a0b0c0', subject: 'old run', rolled_back: true, batch_id: 'b3' }),
        ],
      }),
    })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<SnapshotList />, { client })
    await screen.findByText('analyze: SIM-261112-01')
    expect(api.last('GET /api/git/snapshots')?.query.get('limit')).toBe('20')
    expect(screen.getAllByRole('button', { name: 'Roll back…' })).toHaveLength(1)
    expect(screen.getByText('Rolled back')).toBeInTheDocument()
    expect(screen.getAllByText('2 files')).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: 'Roll back…' }))
    expect(getUi().modal).toEqual({ kind: 'rollbackPreview', batchId: 'batch-1' })
  })

  it('test_snapshot_expands_files_and_colours_patch_by_first_character', async () => {
    const api = mockApi({
      'GET /api/git/snapshots': json({ items: [snapshot()] }),
      'GET /api/git/snapshots/:sha/files': json({ items: [{ path: '25_Sim_Runs/SIM-261112-01.md', status: 'M' }] }),
      'GET /api/git/snapshots/:sha/diff': json({
        path: '25_Sim_Runs/SIM-261112-01.md',
        patch: '@@ -1,2 +1,2 @@\n-status: raw\n+status: processed\n context',
        truncated: true,
      }),
    })
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<SnapshotList />, { client })
    await userEvent.click(await screen.findByRole('button', { name: 'Show files of analyze: SIM-261112-01' }))
    await userEvent.click(await screen.findByRole('button', { name: /25_Sim_Runs\/SIM-261112-01.md/ }))
    const added = await screen.findByText('+status: processed')
    expect(added).toHaveAttribute('data-tone', 'added')
    expect(screen.getByText('-status: raw')).toHaveAttribute('data-tone', 'removed')
    expect(screen.getByText('@@ -1,2 +1,2 @@')).toHaveAttribute('data-tone', 'hunk')
    expect(screen.getByText('The diff was cut at 1 MiB.')).toBeInTheDocument()
    expect(api.last('GET /api/git/snapshots/:sha/diff')?.query.get('path')).toBe('25_Sim_Runs/SIM-261112-01.md')
    expect(within(added.closest('pre') as HTMLElement).queryByRole('link')).toBeNull()
  })

  it('test_snapshot_helpers', () => {
    expect(canRollBack(snapshot())).toBe(true)
    expect(canRollBack(snapshot({ kind: 'agent-snapshot' }))).toBe(false)
    expect(canRollBack(snapshot({ batch_id: null }))).toBe(false)
    expect(patchLineTone(' x')).toBe('plain')
  })
})
