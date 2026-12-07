import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ClipPreview, ClipSaveResult } from '@/api/types'
import { clipOverrides, clipDraft, WebClipModal } from '@/components/capture/WebClipModal'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { envelope, hang, json, mockApi } from '@/test/api'

vi.mock('@/components/markdown/MarkdownPreview', () => ({
  MarkdownPreview: ({ source, variant }: { source: string; variant: string }) => (
    <div data-testid="markdown-preview" data-variant={variant}>
      {source}
    </div>
  ),
}))

function clip(overrides: Partial<ClipPreview> = {}): ClipPreview {
  return {
    clip_id: 'clip-1',
    expires_at: '2026-12-06T10:15:00+09:00',
    result: {
      source_url: 'https://example.org/rmsd',
      requested_url: 'https://example.org/rmsd',
      title: 'Thermal Fluctuations in MD',
      authors: [],
      published: null,
      year: 2024,
      venue: 'Example Notes',
      site: 'Example Lab',
      doi: null,
      arxiv_id: null,
      pdf_url: null,
      description: '',
      language: 'en',
      word_count: 812,
      markdown: '# Thermal Fluctuations in MD\n\nText.',
      math_count: 3,
      warnings: ['no_authors', 'no_doi'],
    },
    suggested_target: 'inbox',
    citekey: 'kim2024thermal',
    citekey_conflict: false,
    suggested_name: 'Thermal Fluctuations in MD',
    name_conflict: false,
    ...overrides,
  }
}

const SAVED: ClipSaveResult = {
  path: '00_Inbox/Thermal Fluctuations in MD.md',
  name: 'Thermal Fluctuations in MD',
  sha256: 'a'.repeat(64),
  filled_keys: [],
}

function renderModal(onClose = vi.fn()) {
  const client = createTestQueryClient()
  seedShell(client)
  const rendered = renderWithProviders(<WebClipModal onClose={onClose} />, { client })
  return { ...rendered, onClose }
}

async function fetchClip(): Promise<void> {
  await userEvent.type(screen.getByLabelText('Web address'), 'https://example.org/rmsd')
  await userEvent.click(screen.getByRole('button', { name: 'Fetch' }))
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('WebClipModal', () => {
  it('test_web_clip_slow_preview_shows_elapsed_time_and_still_working', async () => {
    vi.useFakeTimers()
    try {
      mockApi({ 'POST /api/clip/preview': hang() })
      renderModal()
      fireEvent.change(screen.getByLabelText('Web address'), { target: { value: 'https://arxiv.org/abs/2401.00001' } })
      fireEvent.click(screen.getByRole('button', { name: 'Fetch' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3_000)
      })
      expect(screen.getByText('Fetching the page… 3 s')).toBeInTheDocument()
      expect(screen.queryByText(/Still working/)).not.toBeInTheDocument()
      // arXiv may take 40 s on the server (two fetches): the modal keeps saying it works on it.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000)
      })
      expect(screen.getByText('Fetching the page… 33 s')).toBeInTheDocument()
      expect(screen.getByText(/Still working/)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('test_web_clip_preview_shows_counts_warnings_and_markdown', async () => {
    const api = mockApi({ 'POST /api/clip/preview': json(clip()) })
    renderModal()
    await fetchClip()
    expect(await screen.findByText('No authors were found.')).toBeInTheDocument()
    expect(screen.getByText('No DOI was found.')).toBeInTheDocument()
    expect(screen.getByText(/812 words/)).toHaveTextContent('3 formulas')
    expect(await screen.findByTestId('markdown-preview')).toHaveAttribute('data-variant', 'note')
    expect(api.last('POST /api/clip/preview')?.body).toEqual({ url: 'https://example.org/rmsd' })
    // Starts at suggested_target and names the file to create.
    expect(screen.getByRole('radio', { name: 'Inbox note' })).toBeChecked()
    expect(screen.getByText('Creates Thermal Fluctuations in MD')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Literature import' }))
    expect(screen.getByText('Creates @kim2024thermal.import.md')).toBeInTheDocument()
  })

  it('test_web_clip_save_sends_changed_overrides_and_opens_note', async () => {
    const api = mockApi({
      'POST /api/clip/preview': json(clip()),
      'POST /api/clip/save': json(SAVED, { status: 201 }),
    })
    const { onClose, router } = renderModal()
    await fetchClip()
    await screen.findByText('No authors were found.')
    await userEvent.click(screen.getByText('Edit details'))
    await userEvent.type(screen.getByLabelText('Authors'), 'Minsu Kim')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(api.last('POST /api/clip/save')?.body).toEqual({
      clip_id: 'clip-1',
      target: 'inbox',
      overrides: { authors: ['Minsu Kim'] },
    })
    expect(router.state.location.pathname).toBe('/workspace')
  })

  it('test_web_clip_conflict_blocks_save_until_name_changed', async () => {
    mockApi({ 'POST /api/clip/preview': json(clip({ name_conflict: true })) })
    renderModal()
    await fetchClip()
    expect(await screen.findByText('A note with this name already exists. Change the name.')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Note name'), ' 2')
    expect(save).toBeEnabled()
  })

  it('test_web_clip_expired_offers_fetch_again', async () => {
    const api = mockApi({
      'POST /api/clip/preview': json(clip()),
      'POST /api/clip/save': envelope(404, 'clip_expired'),
    })
    renderModal()
    await fetchClip()
    await userEvent.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText('The preview expired.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Fetch again' }))
    await waitFor(() => expect(api.calls('POST /api/clip/preview')).toHaveLength(2))
  })

  it('test_web_clip_pdf_address_suggests_abstract_page', async () => {
    mockApi({ 'POST /api/clip/preview': envelope(422, 'not_html', { details: { detail: 'pdf' } }) })
    renderModal()
    await fetchClip()
    expect(
      await screen.findByText('This address is a PDF. Enter the address of the abstract page instead.'),
    ).toBeInTheDocument()
    expect(getUi().modal).toBeNull()
  })

  it.each([
    [
      422,
      'bad_input',
      'the URL is not valid',
      'This is not a valid http or https web address, or the page redirects to one that is not.',
    ],
    [
      502,
      'fetch_failed',
      'the page redirects to an invalid URL',
      'The page could not be fetched. Check the address, or try again later.',
    ],
  ])('test_web_clip_error_%#_shows_own_text_not_server_message', async (status, code, serverMessage, text) => {
    mockApi({ 'POST /api/clip/preview': envelope(status, code, { message: serverMessage }) })
    renderModal()
    await fetchClip()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(alert).not.toHaveTextContent(serverMessage)
  })

  it('test_clip_overrides_only_carry_changed_values', () => {
    const preview = clip()
    const draft = clipDraft(preview)
    expect(clipOverrides(preview, draft)).toBeUndefined()
    expect(clipOverrides(preview, { ...draft, year: '2025', doi: ' 10.1/x ' })).toEqual({ year: 2025, doi: '10.1/x' })
  })
})
