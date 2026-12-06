import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { linkHeading, linkName, ModalHost } from '@/components/shell/ModalHost'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { initUi, setUi } from '@/lib/store'
import { json, mockApi } from '@/test/api'
import source from '@/components/shell/ModalHost.tsx?raw'

/** Modules ModalHost must load with React.lazy so they stay out of the entry chunk (06 2.1). */
const LAZY_MODULES = [
  '@/components/capture/QuickCaptureModal',
  '@/components/capture/WebClipModal',
  '@/components/capture/BatchImportModal',
  '@/components/overview/RollbackDialog',
  '@/components/editor/PendingDiffDialog',
]

function renderHost() {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<ModalHost />, { client })
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('ModalHost', () => {
  it('test_modal_host_has_no_static_import_of_modal_modules', () => {
    for (const module of LAZY_MODULES) {
      expect(source).not.toMatch(new RegExp(`^import [^;]*from '${module}'`, 'm'))
      expect(source).toContain(`import('${module}')`)
    }
  })

  it('test_modal_host_lazy_web_clip_modal_opens_from_ui_state', async () => {
    renderHost()
    setUi({ modal: { kind: 'webClip' } })
    expect(await screen.findByRole('dialog', { name: 'Clip a web page' })).toBeInTheDocument()
    setUi({ modal: null })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('test_modal_host_chunk_load_failure_shows_error_dialog_and_closes', async () => {
    vi.resetModules()
    vi.doMock('@/components/capture/BatchImportModal', () => {
      throw new Error('chunk failed')
    })
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const fresh = await import('@/components/shell/ModalHost')
      const store = await import('@/lib/store')
      const testing = await import('@/components/shell/testing')
      store.initUi({ language: 'en' })
      const client = testing.createTestQueryClient()
      testing.seedShell(client)
      testing.renderWithProviders(<fresh.ModalHost />, { client })
      store.setUi({ modal: { kind: 'batchImport' } })
      expect(await screen.findByRole('dialog', { name: 'Something went wrong' })).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Close' }))
      expect(store.getUi().modal).toBeNull()
    } finally {
      error.mockRestore()
      vi.doUnmock('@/components/capture/BatchImportModal')
      vi.resetModules()
    }
  })

  it('test_link_name_and_heading_split_wikilink_target', () => {
    expect(linkName('Plan#Goals|the plan')).toBe('Plan')
    expect(linkHeading('Plan#Goals|the plan')).toBe('Goals')
    expect(linkHeading('Plan#^block-1')).toBeNull()
    expect(linkHeading('Plan')).toBeNull()
    expect(linkHeading('Plan#')).toBeNull()
  })

  it('test_note_chooser_choice_opens_note_at_link_heading', async () => {
    mockApi({
      'GET /api/notes/names': json({
        items: [
          { name: 'Plan', path: 'a/Plan.md', title: 'Plan', type: null, ext: '.md', unique: false },
          { name: 'Plan', path: 'b/Plan.md', title: 'Plan', type: null, ext: '.md', unique: false },
        ],
      }),
    })
    const { router } = renderHost()
    setUi({ modal: { kind: 'noteChooser', target: 'Plan#Goals' } })
    await userEvent.click(await screen.findByRole('button', { name: /b\/Plan\.md/ }))
    expect(router.state.location.pathname).toBe('/workspace')
    expect(router.state.location.search).toBe(`?path=${encodeURIComponent('b/Plan.md')}`)
    expect(router.state.location.state).toEqual({ heading: 'Goals' })
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
