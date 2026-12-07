import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ApprovalList, Candidate, TableResult } from '@/api/types'
import { decksOf } from '@/components/approvals/decks'
import { candidateFixture, detailFixture, jobFixture } from '@/components/approvals/testing'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { Component as ApprovalsPage, nextCandidate } from '@/pages/Approvals'
import { json, mockApi, type RecordedRequest } from '@/test/api'

const first = candidateFixture({
  path: 'review/a.md',
  slide_number: 7,
  target: { ...candidateFixture().target, name: 'A' },
})
const second = candidateFixture({
  path: 'review/b.md',
  slide_number: 100,
  confidence: null,
  invalidated: true,
  target: { ...candidateFixture().target, name: 'B' },
})

function listOf(items: Candidate[]): ApprovalList {
  return {
    items,
    total: items.length,
    limit: 50,
    offset: 0,
    counts: { pending: 2, invalidated: 1, approved: 5, rejected: 3 },
  }
}

function deckRow(title: string, sourcePath: string, status: string | null) {
  return {
    path: `60_PPT/Knowledge/${title}.md`,
    name: title,
    type: 'ppt_knowledge',
    values: { title, source_path: sourcePath, track_b_status: status },
  }
}

const deckTable: TableResult = {
  columns: [],
  rows: [
    deckRow('Done deck', 'done.pptx', 'done'),
    deckRow('Fresh deck', 'fresh.pptx', 'not_run'),
    deckRow('Partial deck', 'partial.pptx', 'incomplete'),
    deckRow('No key deck', 'nokey.pptx', 'disabled'),
  ],
  total: 4,
  truncated: false,
}

function setup({ status = statusFixture(), path = '/approvals' } = {}) {
  const client = createTestQueryClient()
  seedShell(client, status)
  const api = mockApi({
    'GET /api/approvals': (request: RecordedRequest) =>
      json(request.query.get('decision') === 'approved' ? listOf([]) : listOf([first, second])),
    'GET /api/approvals/detail': (request: RecordedRequest) =>
      json(detailFixture({ ...(request.query.get('path') === second.path ? second : first) })),
    'POST /api/tables/query': json(deckTable),
  })
  const view = renderWithProviders(<ApprovalsPage />, { client, path })
  return { api, view }
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('Approvals page', () => {
  it('test_approvals_tabs_show_counts_and_switch_decision', async () => {
    const { api } = setup()
    const tabs = await screen.findByRole('tablist', { name: 'Decision' })
    await waitFor(() => expect(within(tabs).getByRole('tab', { name: /Pending/ })).toHaveTextContent('Pending2'))
    expect(within(tabs).getByRole('tab', { name: /All/ })).toHaveTextContent('All10')
    expect(api.last('GET /api/approvals')?.query.get('decision')).toBe('pending')
    expect(screen.getByLabelText('Include invalidated (1)')).not.toBeChecked()

    await userEvent.click(within(tabs).getByRole('tab', { name: /Approved/ }))
    await waitFor(() => expect(api.last('GET /api/approvals')?.query.get('decision')).toBe('approved'))
    expect(await screen.findByText('No candidates here.')).toBeInTheDocument()
  })

  it('test_approvals_candidate_slide_number_padded_to_two_digits', async () => {
    setup()
    const list = await screen.findByRole('list', { name: 'Candidates' })
    expect(within(list).getByText('Slide 07')).toBeInTheDocument()
    expect(within(list).getByText('Slide 100')).toBeInTheDocument()
    expect(within(list).getByText('Invalidated')).toBeInTheDocument()
  })

  it('test_approvals_filters_send_list_params', async () => {
    const { api } = setup({ path: '/approvals?source_path=fresh.pptx' })
    await screen.findByRole('list', { name: 'Candidates' })
    expect(api.last('GET /api/approvals')?.query.get('source_path')).toBe('fresh.pptx')

    await userEvent.click(screen.getByLabelText('Include invalidated (1)'))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Link method' }), 'llm_inferred')
    await waitFor(() => {
      const query = api.last('GET /api/approvals')?.query
      expect(query?.get('invalidated')).toBe('true')
      expect(query?.get('link_method')).toBe('llm_inferred')
      expect(query?.get('limit')).toBe('50')
    })
  })

  it('test_approvals_decision_moves_to_next_candidate', async () => {
    const { api, view } = setup({ path: `/approvals?path=${encodeURIComponent(first.path)}` })
    api.set({
      'POST /api/approvals/decide': json({ candidate: { ...first, decision: 'approved' }, sync: jobFixture() }),
    })
    await screen.findByRole('list', { name: 'Candidates' })
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(view.router.state.location.search).toBe(`?path=${encodeURIComponent(second.path)}`))
    expect(nextCandidate([first, second], second.path)).toBe(first.path)
    expect(nextCandidate([first], first.path)).toBeNull()
  })

  it('test_approvals_claude_disabled_disables_only_suggest', async () => {
    setup({
      status: statusFixture({
        claude: { enabled: false, model: 'claude-sonnet-5-5', reason: 'no_api_key', last_error: null },
      }),
      path: `/approvals?path=${encodeURIComponent(first.path)}`,
    })
    const suggest = screen.getByRole('button', { name: 'Run suggestions' })
    expect(suggest).toBeDisabled()
    expect(suggest).toHaveAccessibleDescription(/ANTHROPIC_API_KEY/)
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeEnabled()
    expect(await screen.findByRole('list', { name: 'Candidates' })).toBeInTheDocument()
  })

  it('test_approvals_suggest_lists_unrun_decks_first_and_posts_source_path', async () => {
    const { api } = setup()
    api.set({ 'POST /api/approvals/suggest': json({ job: jobFixture({ kind: 'track_b' }) }, { status: 202 }) })
    await userEvent.click(screen.getByRole('button', { name: 'Run suggestions' }))
    const dialog = await screen.findByRole('dialog', { name: 'Suggest links for a deck' })
    const runs = await within(dialog).findAllByRole('button', { name: /^Run: / })
    expect(runs.map((button) => button.getAttribute('aria-label'))).toEqual([
      'Run: Fresh deck',
      'Run: No key deck',
      'Run: Partial deck',
      'Run: Done deck',
    ])
    expect(api.last('POST /api/tables/query')?.body).toMatchObject({ type: 'ppt_knowledge' })

    await userEvent.click(within(dialog).getByRole('button', { name: 'Run: Partial deck' }))
    await waitFor(() => expect(api.last('POST /api/approvals/suggest')?.body).toEqual({ source_path: 'partial.pptx' }))
    expect(await within(dialog).findByRole('button', { name: 'Started: Partial deck' })).toBeDisabled()
  })

  it('test_decks_without_source_path_are_dropped', () => {
    const table: TableResult = { ...deckTable, rows: [deckRow('x', '', 'done'), deckRow('y', 'y.pptx', null)] }
    expect(decksOf(table)).toEqual([{ path: '60_PPT/Knowledge/y.md', title: 'y', sourcePath: 'y.pptx', status: null }])
  })
})
