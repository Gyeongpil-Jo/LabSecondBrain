import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { isApiError } from '@/api/client'
import type { NameHit } from '@/api/types'
import { Dialog } from '@/components/common/Dialog'
import { DiffView } from '@/components/common/DiffView'
import { Drawer } from '@/components/common/Drawer'
import { EmptyState } from '@/components/common/EmptyState'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { NoteCombobox, suggestionValue } from '@/components/common/NoteCombobox'
import { NoteLink } from '@/components/common/NoteLink'
import { hostPath, isAbsolutePathValue, PathText } from '@/components/common/PathText'
import { formatSlideNumber, SlideImage } from '@/components/common/SlideImage'
import { Tabs } from '@/components/common/Tabs'
import {
  capabilitiesFixture,
  createTestQueryClient,
  renderWithProviders,
  seedShell,
  statusFixture,
} from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'
import { apiGet } from '@/api/client'

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

function DialogHarness({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      <Dialog
        open={open}
        onClose={() => {
          onClose()
          setOpen(false)
        }}
        title="Edit"
        description="Change the value"
        footer={<button type="button">Save</button>}
      >
        <input aria-label="Value" />
      </Dialog>
    </>
  )
}

describe('Dialog and Drawer', () => {
  it('test_dialog_traps_focus_and_escape_returns_focus_to_opener', async () => {
    const onClose = vi.fn()
    render(<DialogHarness onClose={onClose} />)
    const opener = screen.getByRole('button', { name: 'Open' })
    await userEvent.click(opener)
    const dialog = screen.getByRole('dialog', { name: 'Edit' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(dialog).toHaveAccessibleDescription('Change the value')
    expect(dialog).toContainElement(document.activeElement as HTMLElement)

    for (let i = 0; i < 6; i += 1) {
      await userEvent.tab()
      expect(dialog).toContainElement(document.activeElement as HTMLElement)
    }
    await userEvent.tab({ shift: true })
    expect(dialog).toContainElement(document.activeElement as HTMLElement)

    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })

  it('test_dialog_backdrop_click_closes', async () => {
    const onClose = vi.fn()
    render(<Dialog open onClose={onClose} title="T" />)
    await userEvent.click(screen.getByTestId('dialog-backdrop'))
    expect(onClose).toHaveBeenCalled()
  })

  it('test_drawer_escape_and_close_button_close', async () => {
    const onClose = vi.fn()
    render(
      <Drawer open onClose={onClose} title="Jobs">
        <button type="button">Inside</button>
      </Drawer>,
    )
    const drawer = screen.getByRole('dialog', { name: 'Jobs' })
    expect(drawer).toContainElement(document.activeElement as HTMLElement)
    await userEvent.keyboard('{Escape}')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })
})

describe('Tabs', () => {
  function Harness() {
    const [value, setValue] = useState('a')
    return (
      <Tabs
        label="Sections"
        value={value}
        onChange={setValue}
        items={[
          { id: 'a', label: 'Alpha' },
          { id: 'b', label: 'Beta', disabledReason: 'Not now' },
          { id: 'c', label: 'Gamma', badge: 3 },
        ]}
      >
        Panel {value}
      </Tabs>
    )
  }

  it('test_tabs_arrow_keys_skip_disabled_and_select', async () => {
    render(<Harness />)
    expect(screen.getByRole('tablist', { name: 'Sections' })).toBeInTheDocument()
    const alpha = screen.getByRole('tab', { name: 'Alpha' })
    expect(alpha).toHaveAttribute('aria-selected', 'true')
    alpha.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: /^Gamma/ })).toHaveFocus()
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel c')
    await userEvent.click(screen.getByRole('tab', { name: 'Beta' }))
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel c')
    await userEvent.keyboard('{Home}')
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel a')
  })
})

describe('DiffView', () => {
  it('test_diff_view_marks_added_removed_and_folds_unchanged', async () => {
    const lines = Array.from({ length: 20 }, (_, i) => `line ${i + 1}`)
    const changed = [...lines]
    changed[10] = 'changed line'
    const { container } = render(<DiffView before={lines.join('\n')} after={changed.join('\n')} />)
    expect(container.querySelectorAll('[data-op="remove"]')).toHaveLength(1)
    expect(container.querySelector('[data-op="add"]')).toHaveTextContent('changed line')
    const unfold = screen.getByRole('button', { name: 'Show 7 unchanged lines' })
    await userEvent.click(unfold)
    expect(screen.getByText('line 1')).toBeInTheDocument()
  })

  it('test_diff_view_identical_texts_say_no_differences', () => {
    render(<DiffView before="a" after="a" />)
    expect(screen.getByText('No differences.')).toBeInTheDocument()
  })
})

describe('SlideImage', () => {
  it('test_slide_number_shown_with_at_least_two_digits', () => {
    expect(formatSlideNumber(7)).toBe('07')
    expect(formatSlideNumber(100)).toBe('100')
    const client = createTestQueryClient()
    seedShell(client)
    renderWithProviders(<SlideImage path="60_PPT/deck/slide-07.png" slideNumber={7} />, { client })
    expect(screen.getByText('Slide 07')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Slide 07' })).toHaveAttribute(
      'src',
      expect.stringContaining('/api/attachments/file?path=60_PPT%2Fdeck%2Fslide-07.png'),
    )
  })

  it('test_slide_image_render_disabled_shows_reason_and_text', () => {
    const client = createTestQueryClient()
    seedShell(
      client,
      statusFixture(),
      capabilitiesFixture({
        tools: { knap: true, clip_bridge: true, ppt_render: false, reasons: { ppt_render: 'soffice missing' } },
      }),
    )
    renderWithProviders(<SlideImage path="x.png" slideNumber={3} text="RMSD plateaus after 50 ns" />, { client })
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('Slide rendering is unavailable: soffice missing')
    expect(screen.getByText('RMSD plateaus after 50 ns')).toBeInTheDocument()
  })
})

describe('PathText', () => {
  it('test_path_text_joins_host_root_and_warns_on_absolute', async () => {
    expect(hostPath('./sample_raw_data', 'apoe-fh/practice.csv')).toBe('./sample_raw_data/apoe-fh/practice.csv')
    expect(hostPath('C:\\data\\', 'a.txt')).toBe('C:\\data\\a.txt')
    expect(isAbsolutePathValue('/abs/a.txt')).toBe(true)
    expect(isAbsolutePathValue('rel/a.txt')).toBe(false)
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<PathText value="/abs/a.txt" root="./raw" warnAbsolute />)
    expect(screen.getByText('/abs/a.txt')).toBeInTheDocument()
    expect(screen.getByText('This is an absolute path. Analysis does not run on it.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Copy path' }))
    expect(writeText).toHaveBeenCalledWith('/abs/a.txt')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })
})

describe('NoteLink', () => {
  it('test_note_link_known_path_unresolved_and_by_name', async () => {
    const api = mockApi({ 'GET /api/notes/resolve': json({ path: '17_Systems/SYS-001.md', ambiguous: false }) })
    const { router } = renderWithProviders(
      <>
        <NoteLink name="SYS-001" path="17_Systems/SYS-001.md" />
        <NoteLink name="Map" path="90_Dashboards/Map.canvas" />
        <NoteLink name="Gone" path={null} />
        <NoteLink name="SYS-001 by name" from="25_Sim_Runs/SIM-261112-01.md" />
      </>,
    )
    expect(screen.getByRole('link', { name: 'SYS-001' })).toHaveAttribute(
      'href',
      '/workspace?path=17_Systems%2FSYS-001.md',
    )
    expect(screen.getByRole('link', { name: 'Map' })).toHaveAttribute(
      'href',
      '/lineage?canvas=90_Dashboards%2FMap.canvas',
    )
    expect(screen.getByText('Gone')).toHaveAttribute('data-unresolved', 'true')
    await userEvent.click(screen.getByRole('link', { name: 'Map' }))
    expect(router.state.location.pathname).toBe('/lineage')
    await userEvent.click(screen.getByRole('button', { name: 'SYS-001 by name' }))
    await waitFor(() => expect(router.state.location.search).toBe('?path=17_Systems%2FSYS-001.md'))
    expect(api.last('GET /api/notes/resolve')?.query.get('from')).toBe('25_Sim_Runs/SIM-261112-01.md')
  })
})

describe('NoteCombobox', () => {
  const hit: NameHit = {
    name: 'SYS-001',
    path: '17_Systems/SYS-001.md',
    title: 'SYS-001',
    type: 'system',
    ext: 'md',
    unique: true,
  }

  it('test_note_combobox_suggests_and_marks_missing_names', async () => {
    mockApi({ 'GET /api/notes/names': json({ items: [hit] }) })
    function Harness() {
      const [value, setValue] = useState('')
      return <NoteCombobox label="System" value={value} onChange={setValue} types={['system']} />
    }
    renderWithProviders(<Harness />)
    const input = screen.getByRole('combobox', { name: 'System' })
    await userEvent.type(input, 'SYS-0')
    await userEvent.click(await screen.findByRole('option', { name: /SYS-001/ }))
    expect(input).toHaveValue('SYS-001')
    await userEvent.type(input, 'x')
    await waitFor(() => expect(input).toHaveAccessibleDescription('No note with this name yet.'))
  })

  it('test_suggestion_value_uses_path_when_name_not_unique', () => {
    expect(suggestionValue(hit)).toBe('SYS-001')
    expect(suggestionValue({ ...hit, unique: false })).toBe('17_Systems/SYS-001')
  })
})

describe('EmptyState and ErrorPanel', () => {
  it('test_empty_state_action_link_and_error_panel_code_message_with_retry', async () => {
    mockApi({ 'GET /api/notes/file': envelope(409, 'note_conflict', { requestId: 'req-1' }) })
    let error: unknown
    try {
      await apiGet('/api/notes/file')
    } catch (caught) {
      error = caught
    }
    expect(isApiError(error)).toBe(true)
    const retry = vi.fn()
    renderWithProviders(
      <>
        <EmptyState title="No samples" action={{ label: 'Create one', to: '/workspace' }} />
        <ErrorPanel error={error} onRetry={retry} />
      </>,
    )
    expect(screen.getByRole('link', { name: 'Create one' })).toHaveAttribute('href', '/workspace')
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Request ID: req-1')
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(retry).toHaveBeenCalled()
    expect(getUi().language).toBe('en')
  })
})
