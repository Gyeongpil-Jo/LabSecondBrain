import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ProfileFileSaveResult, ProfileInfo, ProfileLoadReport } from '@/api/types'
import { editorLanguageFor, NEW_TEMPLATE_TEXT, ProfileFiles, TEMPLATE_NAME } from '@/components/settings/ProfileFiles'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { initUi } from '@/lib/store'
import { envelope, json, mockApi } from '@/test/api'

vi.mock('@/components/editor/CodeEditor', () => ({
  CodeEditor: ({
    value,
    onChange,
    language,
    readOnly,
  }: {
    value: string
    onChange: (value: string) => void
    language: string
    readOnly?: boolean
  }) => (
    <textarea
      aria-label="Code"
      data-language={language}
      readOnly={readOnly}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  ),
}))

const SHA_A = 'a'.repeat(64)
const SHA_B = 'b'.repeat(64)
const SHA_C = 'c'.repeat(64)

const MY_SIM: ProfileInfo = {
  id: 'my-sim',
  name: { ko: '내 시뮬레이션', en: 'My Sim' },
  description: null,
  source: 'user',
  valid: true,
  errors: [],
  cloned_from: 'computational-sim',
  active: false,
  editable: true,
  trust: 'required',
}

const FILES = {
  items: [
    { path: 'profile.yaml', size: 100, sha256: SHA_A, editable: true },
    { path: 'templates/system.knap.md', size: 50, sha256: SHA_A, editable: true },
    { path: 'plugins/fit.py', size: 1234, sha256: 'f'.repeat(64), editable: false },
  ],
}

const VALID: ProfileLoadReport = {
  id: 'my-sim',
  source: 'user',
  dir: '/data/user_profiles/my-sim',
  valid: true,
  errors: [],
}

function renderFiles(profile: ProfileInfo = MY_SIM) {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<ProfileFiles profile={profile} />, { client })
}

async function openYaml(): Promise<HTMLTextAreaElement> {
  await userEvent.click(await screen.findByRole('button', { name: 'profile.yaml' }))
  return (await screen.findByLabelText('Code')) as HTMLTextAreaElement
}

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('ProfileFiles', () => {
  it('test_profile_file_save_uses_if_match_and_shows_report', async () => {
    const saved: ProfileFileSaveResult = { path: 'profile.yaml', sha256: SHA_B, report: VALID }
    const api = mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'GET /api/profiles/:id/file': json({ path: 'profile.yaml', text: 'id: my-sim\n', sha256: SHA_A, editable: true }),
      'PUT /api/profiles/:id/file': json(saved),
    })
    renderFiles()
    const editor = await openYaml()
    expect(editor).toHaveAttribute('data-language', 'yaml')
    fireEvent.change(editor, { target: { value: 'id: my-sim\nname: x\n' } })
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('The profile is valid.')).toBeInTheDocument()
    const sent = api.last('PUT /api/profiles/:id/file')
    expect(sent?.query.get('path')).toBe('profile.yaml')
    expect(sent?.headers.get('If-Match')).toBe(`"${SHA_A}"`)
    expect(sent?.body).toEqual({ text: 'id: my-sim\nname: x\n' })
    expect(screen.queryByText('Unsaved changes')).toBeNull()
  })

  it('test_profile_file_validate_sends_unsaved_draft', async () => {
    const api = mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'GET /api/profiles/:id/file': json({ path: 'profile.yaml', text: 'id: my-sim\n', sha256: SHA_A, editable: true }),
      'POST /api/profiles/:id/validate': json({
        ...VALID,
        valid: false,
        errors: [{ code: 'yaml_syntax', path: 'profile.yaml', message: 'bad' }],
      }),
    })
    renderFiles()
    const editor = await openYaml()
    fireEvent.change(editor, { target: { value: 'id: [' } })
    await userEvent.click(screen.getByRole('button', { name: 'Validate' }))
    expect(await screen.findByText('The profile has 1 errors.')).toBeInTheDocument()
    expect(screen.getByText('yaml_syntax')).toBeInTheDocument()
    expect(api.last('POST /api/profiles/:id/validate')?.body).toEqual({ files: { 'profile.yaml': 'id: [' } })
    expect(api.calls('PUT /api/profiles/:id/file')).toHaveLength(0)
  })

  it('test_profile_file_invalid_save_shows_details_report', async () => {
    mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'GET /api/profiles/:id/file': json({ path: 'profile.yaml', text: 'id: my-sim\n', sha256: SHA_A, editable: true }),
      'PUT /api/profiles/:id/file': envelope(422, 'profile_invalid', {
        details: {
          report: { ...VALID, valid: false, errors: [{ code: 'reserved_key', path: 'profile.yaml', message: 'm' }] },
        },
      }),
    })
    renderFiles()
    const editor = await openYaml()
    fireEvent.change(editor, { target: { value: 'x' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('reserved_key')).toBeInTheDocument()
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
  })

  it('test_profile_file_conflict_shows_disk_diff_and_overwrites_with_current_sha', async () => {
    let puts = 0
    const api = mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'GET /api/profiles/:id/file': json({ path: 'profile.yaml', text: 'id: my-sim\n', sha256: SHA_A, editable: true }),
      'PUT /api/profiles/:id/file': () => {
        puts += 1
        return puts === 1
          ? envelope(409, 'write_conflict', {
              details: {
                path: 'profile.yaml',
                expected_sha256: SHA_A,
                actual_sha256: SHA_C,
                actual_mtime: null,
                current: { sha256: SHA_C, text: 'id: my-sim\nfrom: disk\n' },
              },
            })
          : json({ path: 'profile.yaml', sha256: SHA_B, report: VALID })
      },
    })
    renderFiles()
    const editor = await openYaml()
    fireEvent.change(editor, { target: { value: 'id: my-sim\nfrom: me\n' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const conflict = await screen.findByRole('region', { name: 'The file changed on disk' })
    expect(conflict).toHaveTextContent('from: disk')
    await userEvent.click(screen.getByRole('button', { name: 'Overwrite with mine' }))
    await userEvent.click(screen.getByRole('button', { name: 'Overwrite with mine' }))
    await waitFor(() => expect(api.calls('PUT /api/profiles/:id/file')).toHaveLength(2))
    expect(api.last('PUT /api/profiles/:id/file')?.headers.get('If-Match')).toBe(`"${SHA_C}"`)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'The file changed on disk' })).toBeNull())
  })

  it('test_new_template_is_saved_without_if_match', async () => {
    const api = mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'POST /api/templates/validate': json({ valid: true, diagnostics: [] }),
      'PUT /api/profiles/:id/file': json({ path: 'templates/run_note.knap.md', sha256: SHA_B, report: VALID }),
    })
    renderFiles()
    await userEvent.click(await screen.findByRole('button', { name: 'New template' }))
    await userEvent.type(screen.getByLabelText('Template name'), 'Run')
    expect(screen.getByText('Use lowercase letters, digits and _, starting with a letter.')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Template name'))
    await userEvent.type(screen.getByLabelText('Template name'), 'run_note')
    await userEvent.click(screen.getByRole('button', { name: 'Open' }))
    const editor = await screen.findByLabelText('Code')
    expect(editor).toHaveAttribute('data-language', 'knap')
    expect(editor).toHaveValue(NEW_TEMPLATE_TEXT)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.calls('PUT /api/profiles/:id/file')).toHaveLength(1))
    const sent = api.last('PUT /api/profiles/:id/file')
    expect(sent?.query.get('path')).toBe('templates/run_note.knap.md')
    expect(sent?.headers.get('If-Match')).toBeNull()
  })

  it('test_new_template_with_taken_name_shows_file_exists', async () => {
    mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'POST /api/templates/validate': json({ valid: true, diagnostics: [] }),
      'PUT /api/profiles/:id/file': envelope(409, 'file_exists'),
    })
    renderFiles()
    await userEvent.click(await screen.findByRole('button', { name: 'New template' }))
    await userEvent.type(screen.getByLabelText('Template name'), 'system')
    await userEvent.click(screen.getByRole('button', { name: 'Open' }))
    await screen.findByLabelText('Code')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('A file already exists at this path.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'The file changed on disk' })).toBeNull()
  })

  it('test_plugin_file_shows_path_size_sha_and_confirmation_only', async () => {
    const api = mockApi({
      'GET /api/profiles/:id/files': json(FILES),
      'GET /api/profiles/:id/plugins': json({ profile_id: 'my-sim', trust: 'required', confirmed_at: null, files: [] }),
    })
    renderFiles()
    await userEvent.click(await screen.findByRole('button', { name: 'plugins/fit.py' }))
    expect(await screen.findByText('Not confirmed')).toBeInTheDocument()
    expect(screen.getByText('1234 bytes')).toBeInTheDocument()
    expect(screen.queryByLabelText('Code')).toBeNull()
    expect(api.calls('GET /api/profiles/:id/file')).toHaveLength(0)
  })

  it('test_profile_file_helpers', () => {
    expect(editorLanguageFor('profile.yaml')).toBe('yaml')
    expect(editorLanguageFor('templates/a.knap.md')).toBe('knap')
    expect(TEMPLATE_NAME.test('run_2')).toBe(true)
    expect(TEMPLATE_NAME.test('2run')).toBe(false)
  })
})
