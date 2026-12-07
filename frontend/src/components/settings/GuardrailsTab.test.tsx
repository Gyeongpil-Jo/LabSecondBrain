import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { AuditRecord } from '@/api/types'
import { GuardrailsTab } from '@/components/settings/GuardrailsTab'
import { JsonView, jsonText } from '@/components/settings/JsonView'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'

function record(seq: number, overrides: Partial<AuditRecord> = {}): AuditRecord {
  return {
    seq,
    ts: '2026-12-06T10:00:00+09:00',
    result: 'allowed',
    origin: 'human_edit',
    origin_detail: 'api:notes.save',
    batch_id: null,
    action: null,
    op: 'write',
    path: `17_Systems/SYS-${seq}.md`,
    path_class: 'entity_note',
    rule: 'human_edit',
    code: null,
    keys: null,
    before_sha256: null,
    after_sha256: null,
    commit: null,
    details: null,
    ...overrides,
  }
}

/** EffectivePolicy.describe() as GET /api/guardrails/rules sends it (02 3.4). */
const RULES = {
  policy: 'ok',
  load_error: null,
  rules: {
    version: 1,
    read_only_roots: [{ id: 'raw', container_path: '/data/raw' }],
    writable_extensions: { anywhere: ['.md', '.canvas'], attachments: ['.png'] },
    classes: [
      {
        id: 'candidate',
        patterns: ['00_Inbox/PPT_연결검토/*.md'],
        protected: false,
        generated: true,
        allowed: { human_edit: [], human_triggered: [], agent: [{ op: 'create', rule: 'create.machine', when: [] }] },
      },
    ],
    protected_classes: ['template', 'lit_human'],
    origin_detail_limits: [],
    limits: { max_note_bytes: 5_242_880, max_attachment_bytes: 20_971_520 },
  },
}

/** While rules.yaml fails to load the server sends no rules. */
const RULES_ERROR = { policy: 'error', load_error: 'rules.yaml: line 3: unknown key', rules: {} }

function renderTab() {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<GuardrailsTab />, { client })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('GuardrailsTab', () => {
  it('test_guardrails_show_policy_error_and_rule_tables', async () => {
    const api = mockApi({
      'GET /api/guardrails/rules': json(RULES),
      'GET /api/guardrails/audit-log': json({ items: [], next_before_seq: null }),
    })
    const { unmount } = renderTab()
    expect(await screen.findByText('/data/raw')).toBeInTheDocument()
    expect(screen.getByText('00_Inbox/PPT_연결검토/*.md')).toBeInTheDocument()
    expect(screen.getByText('template, lit_human')).toBeInTheDocument()
    expect(screen.getByText('No audit records.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save|edit|delete/i })).toBeNull()
    unmount()
    api.set({ 'GET /api/guardrails/rules': json(RULES_ERROR) })
    renderTab()
    expect(await screen.findByText(/Failed to load/)).toBeInTheDocument()
    expect(screen.getByText('rules.yaml: line 3: unknown key')).toBeInTheDocument()
  })

  it('test_guardrails_audit_log_filters_pages_and_expands_details', async () => {
    const api = mockApi({
      'GET /api/guardrails/rules': json({ policy: 'ok', load_error: null, rules: {} }),
      'GET /api/guardrails/audit-log': (req) =>
        req.query.get('before_seq') === '10'
          ? json({ items: [record(9)], next_before_seq: null })
          : json({
              items: [record(11, { result: 'denied', code: 'human_area', details: { keys: ['status'] } }), record(10)],
              next_before_seq: 10,
            }),
    })
    renderTab()
    expect(await screen.findByText('17_Systems/SYS-11.md')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load older records' }))
    expect(await screen.findByText('17_Systems/SYS-9.md')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load older records' })).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Show details of record 11' }))
    expect(screen.getByText(/"keys"/)).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Result'), 'denied')
    await userEvent.selectOptions(screen.getByLabelText('Origin'), 'agent')
    await waitFor(() => {
      const last = api.last('GET /api/guardrails/audit-log')
      expect(last?.query.get('result')).toBe('denied')
      expect(last?.query.get('origin')).toBe('agent')
    })
  })

  it('test_json_view_renders_text_only', () => {
    expect(jsonText(['a', 1, null])).toBe('a, 1, ')
    expect(jsonText({ a: 1 })).toBe('{"a":1}')
    renderWithProviders(<JsonView value={{ html: '<img src=x onerror=alert(1)>' }} />)
    const cell = screen.getByText('<img src=x onerror=alert(1)>')
    expect(within(cell.closest('table') as HTMLElement).queryByRole('img')).toBeNull()
  })
})
