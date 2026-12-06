import { getGuardrailAuditLog, getGuardrailRules } from '@/api/guardrails'
import { expectRoute, type RouteExpectation } from '@/test/api'

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_guardrail_rules_calls_rules', route: 'GET /api/guardrails/rules', call: () => getGuardrailRules() },
  {
    name: 'get_guardrail_audit_log_sends_cursor_and_filters',
    route: 'GET /api/guardrails/audit-log',
    call: () => getGuardrailAuditLog({ limit: 200, before_seq: 900, result: 'denied', origin: 'agent' }),
    query: { limit: '200', before_seq: '900', result: 'denied', origin: 'agent' },
  },
]

describe('guardrails api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })
})
