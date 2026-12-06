import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { keys } from '@/api/keys'
import type { Job, RelatedSlide } from '@/api/types'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { RelatedSlides, isAutoLink } from '@/components/workspace/RelatedSlides'
import { getUi, setUi } from '@/lib/store'
import { envelope, json, mockApi, type Routes } from '@/test/api'

const NOTE = 'Concepts/Josephson junction.md'

function slide(overrides: Partial<RelatedSlide>): RelatedSlide {
  return {
    import_path: 'PPT_Imports/group-meeting.import.md',
    deck: 'group-meeting.pptx',
    slide_number: 7,
    image_path: 'Attachments/PPT_Imports/abc/slide-07.png',
    link_method: null,
    evidence_sentence: null,
    candidate_path: null,
    ...overrides,
  }
}

const AUTO = slide({ link_method: 'exact_name', evidence_sentence: 'The Josephson junction was measured.' })
const CANDIDATE = slide({ slide_number: 100, link_method: 'claude', candidate_path: 'Candidates/c1.md' })
const IMPORTED = slide({ slide_number: 3, deck: 'other.pptx', import_path: 'PPT_Imports/other.import.md' })

const JOB: Job = {
  id: 'job-1',
  kind: 'knowledge_sync',
  key: 'group-meeting',
  state: 'queued',
  deduplicated: false,
  created_at: '2026-12-06T09:00:00+09:00',
  started_at: null,
  finished_at: null,
  batch_ids: [],
  result: null,
  error: null,
}

function setup(routes: Routes = {}) {
  setUi({ notices: [] })
  const client = createTestQueryClient()
  seedShell(client)
  const api = mockApi({
    'GET /api/notes/related-slides': json({ items: [AUTO, CANDIDATE, IMPORTED] }),
    'POST /api/approvals/unlink': json({ candidate: {}, sync: JOB }, { status: 201 }),
    ...routes,
  })
  const rendered = renderWithProviders(<RelatedSlides path={NOTE} />, { client })
  return { ...rendered, api, client }
}

async function confirmUnlink(): Promise<void> {
  const buttons = await screen.findAllByRole('button', { name: 'Unlink' })
  expect(buttons).toHaveLength(1)
  fireEvent.click(buttons[0] as HTMLElement)
  const dialog = await screen.findByRole('dialog', { name: 'Remove this automatic link?' })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Unlink this slide' }))
}

describe('RelatedSlides', () => {
  it('test_related_slide_unlink_calls_approvals_unlink', async () => {
    const { api, client } = setup()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const items = await screen.findAllByTestId('related-slide')
    // Only the automatic link (no candidate file) has the button.
    expect(within(items[0] as HTMLElement).getByRole('button', { name: 'Unlink' })).toBeInTheDocument()
    expect(within(items[1] as HTMLElement).queryByRole('button', { name: 'Unlink' })).toBeNull()
    expect(within(items[2] as HTMLElement).queryByRole('button', { name: 'Unlink' })).toBeNull()

    await confirmUnlink()
    await waitFor(() => expect(api.calls('POST /api/approvals/unlink')).toHaveLength(1))
    expect(api.last('POST /api/approvals/unlink')?.body).toEqual({
      import_path: 'PPT_Imports/group-meeting.import.md',
      slide_number: 7,
      target_note: NOTE,
    })
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.relatedSlides(NOTE) }))
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['approvals'] })
    expect(getUi().notices.map((notice) => notice.text)).toContain('Started: Knowledge sync')
  })

  it('test_related_slide_unlink_without_sync_job_reports_success', async () => {
    // approvals.py: sync is null when no worker supervisor runs.
    const { api } = setup({ 'POST /api/approvals/unlink': json({ candidate: {}, sync: null }, { status: 201 }) })
    await confirmUnlink()
    await waitFor(() => expect(api.calls('POST /api/approvals/unlink')).toHaveLength(1))
    await waitFor(() =>
      expect(getUi().notices.map((notice) => notice.text)).toContain(
        'The link was removed. The knowledge note is updated in the background.',
      ),
    )
    expect(getUi().notices.map((notice) => notice.text)).not.toContain('Started: Knowledge sync')
  })

  it('test_related_slide_number_padded_to_two_digits', async () => {
    setup()
    const items = await screen.findAllByTestId('related-slide')
    expect(within(items[0] as HTMLElement).getByText('Slide 07')).toBeInTheDocument()
    expect(within(items[1] as HTMLElement).getByText('Slide 100')).toBeInTheDocument()
    expect(within(items[2] as HTMLElement).getByText('Slide 03')).toBeInTheDocument()
  })

  it('test_candidate_slide_links_to_approvals', async () => {
    setup()
    const link = await screen.findByRole('link', { name: 'Open the candidate in Approvals' })
    expect(link).toHaveAttribute('href', `/approvals?path=${encodeURIComponent('Candidates/c1.md')}`)
  })

  it('test_unlink_already_removed_reports_and_refetches', async () => {
    const { api } = setup({ 'POST /api/approvals/unlink': envelope(409, 'auto_link_not_found') })
    await confirmUnlink()
    await waitFor(() => expect(getUi().notices.map((notice) => notice.text)).toContain('The link was already removed.'))
    await waitFor(() => expect(api.calls('GET /api/notes/related-slides').length).toBeGreaterThan(1))
  })

  it('test_unlink_existing_candidate_links_to_it', async () => {
    setup({
      'POST /api/approvals/unlink': envelope(409, 'note_exists', { details: { path: 'Candidates/existing.md' } }),
    })
    await confirmUnlink()
    const link = await screen.findByRole('link', { name: 'Open it in Approvals' })
    expect(link).toHaveAttribute('href', `/approvals?path=${encodeURIComponent('Candidates/existing.md')}`)
  })

  it('test_auto_link_needs_method_and_no_candidate', () => {
    expect(isAutoLink(AUTO)).toBe(true)
    expect(isAutoLink(CANDIDATE)).toBe(false)
    expect(isAutoLink(IMPORTED)).toBe(false)
  })
})
