import {
  getGitStatus,
  getSnapshotDiff,
  getSnapshotFiles,
  listSnapshots,
  previewRollback,
  rollbackBatch,
} from '@/api/git'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = '0123abc'

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_git_status_calls_status', route: 'GET /api/git/status', call: () => getGitStatus() },
  {
    name: 'list_snapshots_sends_limit_and_kind',
    route: 'GET /api/git/snapshots',
    call: () => listSnapshots({ limit: 20, kind: 'agent' }),
    query: { limit: '20', kind: 'agent' },
  },
  {
    name: 'get_snapshot_files_uses_sha_segment',
    route: 'GET /api/git/snapshots/:sha/files',
    call: () => getSnapshotFiles(SHA),
    params: { sha: SHA },
  },
  {
    name: 'get_snapshot_diff_sends_path',
    route: 'GET /api/git/snapshots/:sha/diff',
    call: () => getSnapshotDiff(SHA, 'a.md'),
    params: { sha: SHA },
    query: { path: 'a.md' },
  },
  {
    name: 'preview_rollback_sends_batch_id_query',
    route: 'GET /api/git/rollback/preview',
    call: () => previewRollback('b-1'),
    query: { batch_id: 'b-1' },
  },
  {
    name: 'rollback_batch_posts_batch_id',
    route: 'POST /api/git/rollback',
    call: () => rollbackBatch('b-1'),
    body: { batch_id: 'b-1' },
  },
]

describe('git api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
