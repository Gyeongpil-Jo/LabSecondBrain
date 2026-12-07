import { getAuditSummary, listAuditReports, runAudit } from '@/api/audit'
import { expectRoute, type RouteExpectation } from '@/test/api'

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_audit_summary_calls_summary', route: 'GET /api/audit/summary', call: () => getAuditSummary() },
  { name: 'run_audit_posts_without_body', route: 'POST /api/audit/run', call: () => runAudit() },
  {
    name: 'list_audit_reports_sends_limit',
    route: 'GET /api/audit/reports',
    call: () => listAuditReports(5),
    query: { limit: '5' },
  },
]

describe('audit api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
