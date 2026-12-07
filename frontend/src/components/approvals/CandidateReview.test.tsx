import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { keys } from '@/api/keys'
import type { CandidateDetail } from '@/api/types'
import { CandidateReview, hasModelOutput } from '@/components/approvals/CandidateReview'
import { candidateFixture, detailFixture, jobFixture, SHA } from '@/components/approvals/testing'
import { createTestQueryClient, renderWithProviders, seedShell, statusFixture } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

function renderReview(detail: CandidateDetail, onDecided = vi.fn()) {
  const client = createTestQueryClient()
  seedShell(client)
  const api = mockApi({ 'GET /api/approvals/detail': json(detail) })
  const view = renderWithProviders(<CandidateReview path={detail.path} onDecided={onDecided} />, { client })
  return { api, client, onDecided, view }
}

describe('CandidateReview', () => {
  it('test_approvals_evidence_span_highlight_uses_code_points', async () => {
    // Two characters outside the BMP before the evidence: UTF-16 offsets would start the mark two units early.
    const slideText = '🧪🔬 RMSD rises to 1.4 nm. Next line'
    renderReview(detailFixture({ slide_text: slideText, evidence_span: [3, 24] }))
    const mark = await screen.findByText('RMSD rises to 1.4 nm.', { selector: 'mark' })
    expect(mark.tagName).toBe('MARK')
    expect(screen.getByTestId('slide-text')).toHaveTextContent(slideText)
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
  })

  it('test_approvals_real_payload_outside_bmp_highlights_evidence_sentence', async () => {
    // Printed by the backend (knowledge_views.py) for an NFD source: slide_text is NFC and the span
    // [13, 24] counts code points. '🙂' and '𝛼' are outside the BMP, so UTF-16 offsets would be 2 off.
    const slideText = '🙂 단백질 𝛼 영역에서 나선이 조금 풀린다. 🧪 끝'
    renderReview(
      detailFixture({ slide_text: slideText, evidence_span: [13, 24], evidence_sentence: '나선이 조금 풀린다.' }),
    )
    expect(await screen.findByText('나선이 조금 풀린다.', { selector: 'mark' })).toBeInTheDocument()
    expect(screen.getByTestId('slide-text')).toHaveTextContent(slideText)
  })

  it('test_approvals_slide_text_null_says_slide_is_gone', async () => {
    // knowledge_views.py: slide_text is null when the import note or the slide no longer exists.
    renderReview(detailFixture({ slide_text: null, evidence_span: null, invalidated: true }))
    expect(
      await screen.findByText('The import note or this slide is gone, so the slide text cannot be shown.'),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('slide-text')).toBeNull()
  })

  it('test_approvals_decide_without_sync_job_still_advances', async () => {
    // approvals.py: sync is null when no worker supervisor runs.
    const detail = detailFixture()
    const { api, client, onDecided } = renderReview(detail)
    const decided = candidateFixture({ decision: 'rejected', sha256: 'e'.repeat(64) })
    api.set({ 'POST /api/approvals/decide': json({ candidate: decided, sync: null }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith(decided))
    expect(client.getQueryCache().findAll({ queryKey: ['jobs'] })).toHaveLength(0)
  })

  it('test_approvals_null_span_disables_approve', async () => {
    renderReview(detailFixture({ evidence_span: null, invalidated: true }))
    const approve = await screen.findByRole('button', { name: 'Approve' })
    expect(approve).toBeDisabled()
    expect(approve).toHaveAttribute(
      'title',
      'The evidence sentence is not on the current slide. It cannot be approved.',
    )
    expect(screen.getByRole('alert')).toHaveTextContent('The evidence sentence is not on the current slide.')
    expect(screen.getByTestId('slide-text').querySelector('mark')).toBeNull()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled()
  })

  it('test_approvals_invalidated_only_warns_and_allows_approve', async () => {
    renderReview(detailFixture({ invalidated: true }))
    expect(await screen.findByRole('note')).toHaveTextContent('The slide changed after this candidate was made.')
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
  })

  it('test_approvals_approve_sends_if_match_updates_cache_and_advances', async () => {
    const detail = detailFixture()
    const { api, client, onDecided } = renderReview(detail)
    const decided = candidateFixture({ decision: 'approved', sha256: 'e'.repeat(64) })
    api.set({ 'POST /api/approvals/decide': json({ candidate: decided, sync: jobFixture() }) })

    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }))

    await waitFor(() => expect(onDecided).toHaveBeenCalledWith(decided))
    const request = api.last('POST /api/approvals/decide')
    expect(request?.body).toEqual({ path: detail.path, decision: 'approved' })
    expect(request?.headers.get('If-Match')).toBe(`"${SHA}"`)
    expect(client.getQueryData<CandidateDetail>(keys.approvalDetail(detail.path))?.decision).toBe('approved')
    expect(client.getQueryData<CandidateDetail>(keys.approvalDetail(detail.path))?.slide_text).toBe(detail.slide_text)
    expect(getUi().notices.map((notice) => notice.text)).toContain('Approved: @chernyaeva2023apoe')
  })

  it('test_approvals_write_conflict_rereads_candidate_without_resending', async () => {
    const detail = detailFixture()
    const { api, onDecided } = renderReview(detail)
    api.set({ 'POST /api/approvals/decide': envelope(409, 'write_conflict') })

    await userEvent.click(await screen.findByRole('button', { name: 'Reject' }))

    await waitFor(() => expect(api.calls('GET /api/approvals/detail')).toHaveLength(2))
    expect(api.calls('POST /api/approvals/decide')).toHaveLength(1)
    expect(onDecided).not.toHaveBeenCalled()
    expect(getUi().notices.map((notice) => notice.text)).toContain(
      'The candidate file changed. It was reloaded; review it and decide again.',
    )
  })

  it('test_approvals_approved_offers_unlink_and_rejected_offers_approve_again', async () => {
    const approved = renderReview(detailFixture({ decision: 'approved' }))
    expect(await screen.findByRole('button', { name: 'Unlink' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    approved.view.unmount()

    const { api } = renderReview(detailFixture({ decision: 'rejected', reason: '', confidence: null }))
    api.set({
      'POST /api/approvals/decide': json({ candidate: candidateFixture({ decision: 'approved' }), sync: jobFixture() }),
    })
    const approveAgain = await screen.findByRole('button', { name: 'Approve again' })
    // A rejected auto-link record has no model output section (06 6.4).
    expect(screen.queryByText('Model output')).not.toBeInTheDocument()
    await userEvent.click(approveAgain)
    await waitFor(() => expect(api.last('POST /api/approvals/decide')?.body).toMatchObject({ decision: 'approved' }))
  })

  it('test_approvals_model_output_is_marked_and_shown_as_plain_text', async () => {
    renderReview(detailFixture({ reason: '**bold** [[Link]]' }))
    expect(await screen.findByText('Model output')).toBeInTheDocument()
    expect(screen.getByText('**bold** [[Link]]')).toBeInTheDocument()
    expect(hasModelOutput(candidateFixture({ reason: ' ', confidence: null }))).toBe(false)
  })

  it('test_approvals_read_only_vault_disables_decisions', async () => {
    const client = createTestQueryClient()
    seedShell(client, statusFixture({ vault: 'read_only' }))
    mockApi({ 'GET /api/approvals/detail': json(detailFixture()) })
    renderWithProviders(<CandidateReview path={detailFixture().path} onDecided={vi.fn()} />, { client })
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()
  })
})
