import { decideApproval, getApprovalDetail, listApprovals, suggestLinks, unlinkAutoLink } from '@/api/approvals'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)
const CANDIDATE = '00_Inbox/PPT_연결검토/deck · Slide 01.md'

const cases: (RouteExpectation & { name: string })[] = [
  {
    name: 'list_approvals_sends_filters',
    route: 'GET /api/approvals',
    call: () =>
      listApprovals({
        decision: 'all',
        invalidated: true,
        link_method: 'llm',
        source_path: 'd.pptx',
        q: 'x',
        limit: 50,
        offset: 50,
      }),
    query: {
      decision: 'all',
      invalidated: 'true',
      link_method: 'llm',
      source_path: 'd.pptx',
      q: 'x',
      limit: '50',
      offset: '50',
    },
  },
  { name: 'list_approvals_default_sends_nothing', route: 'GET /api/approvals', call: () => listApprovals() },
  {
    name: 'get_approval_detail_sends_path',
    route: 'GET /api/approvals/detail',
    call: () => getApprovalDetail(CANDIDATE),
    query: { path: CANDIDATE },
  },
  {
    name: 'decide_approval_sends_decision_with_candidate_sha',
    route: 'POST /api/approvals/decide',
    call: () => decideApproval(CANDIDATE, 'approved', SHA),
    body: { path: CANDIDATE, decision: 'approved' },
    ifMatch: SHA,
  },
  {
    name: 'suggest_links_sends_source_path',
    route: 'POST /api/approvals/suggest',
    call: () => suggestLinks('group/2026-10-26.pptx'),
    body: { source_path: 'group/2026-10-26.pptx' },
  },
  {
    name: 'unlink_auto_link_sends_import_path_slide_and_target',
    route: 'POST /api/approvals/unlink',
    call: () => unlinkAutoLink({ import_path: 'a.import.md', slide_number: 7, target_note: '17_Systems/SYS-001.md' }),
    body: { import_path: 'a.import.md', slide_number: 7, target_note: '17_Systems/SYS-001.md' },
  },
]

describe('approvals api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
