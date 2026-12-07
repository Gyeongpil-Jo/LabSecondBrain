import { fireEvent, screen, waitFor } from '@testing-library/react'
import { keys } from '@/api/keys'
import type { NoteDoc } from '@/api/types'
import {
  SHA_A,
  SHA_B,
  fieldFixture,
  noteDocFixture,
  propertyFixture,
  saveResultFixture,
} from '@/components/editor/fixtures'
import { PropertiesEditor } from '@/components/editor/PropertiesEditor'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { envelope, json, mockApi } from '@/test/api'

const PROFILE = {
  id: 'computational-sim',
  profile: { entities: { system: { status_colors: { prepared: '5', in_use: '3' } } } },
}

function setup(doc: NoteDoc, props: { readOnlyReason?: string | null; onRevealKey?: (key: string) => void } = {}) {
  const client = createTestQueryClient()
  seedShell(client)
  client.setQueryData(keys.noteFile(doc.path), doc)
  const patched = noteDocFixture({
    sha256: SHA_B,
    properties: [
      propertyFixture({ key: 'type', value: 'system', raw: 'system', declared: false }),
      propertyFixture({ key: 'status', type: 'enum', value: 'in_use', raw: '"in_use"' }),
    ],
  })
  const api = mockApi({
    'GET /api/profiles/:id': json(PROFILE),
    'PATCH /api/notes/properties': json({ ...saveResultFixture(), properties: patched.properties }),
    'GET /api/notes/file': json(patched),
  })
  const rendered = renderWithProviders(<PropertiesEditor doc={doc} {...props} />, { client })
  return { ...rendered, api, client }
}

describe('PropertiesEditor', () => {
  it('test_properties_status_change_sends_single_key_patch_with_if_match', async () => {
    const { api, client } = setup(noteDocFixture())
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'in_use' } })

    await waitFor(() => expect(api.calls('PATCH /api/notes/properties')).toHaveLength(1))
    const request = api.calls('PATCH /api/notes/properties')[0]
    expect(request?.query.get('path')).toBe('17_Systems/SYS-002.md')
    expect(request?.headers.get('If-Match')).toBe(`"${SHA_A}"`)
    expect(request?.body).toEqual({ set: [{ key: 'status', value: 'in_use', type: 'enum' }], remove: [] })
    // The note is read again so the text editor shows the patched file.
    await waitFor(() =>
      expect(client.getQueryData<NoteDoc>(keys.noteFile('17_Systems/SYS-002.md'))?.sha256).toBe(SHA_B),
    )
  })

  it('test_properties_status_shows_profile_status_colour', async () => {
    const { container } = setup(noteDocFixture())
    await waitFor(() => expect(container.querySelector('[data-status-color="5"]')).not.toBeNull())
  })

  it('test_properties_locked_owner_field_is_read_only', () => {
    const doc = noteDocFixture({
      properties: [propertyFixture({ key: 'quality', type: 'enum', value: 'ok', raw: 'ok' })],
      entity: {
        profile_id: 'p',
        type: 'sim_input',
        label: { ko: 'd', en: 'd' },
        fields: [fieldFixture({ key: 'quality', type: 'enum', owner: 'system', values: ['ok', 'check'] })],
      },
    })
    setup(doc)
    expect(screen.queryByRole('combobox', { name: 'quality' })).toBeNull()
    expect(screen.getAllByLabelText('Written by the app or a plugin; read-only here.').length).toBeGreaterThan(0)
  })

  it('test_properties_source_only_issue_offers_fix_in_source', () => {
    const onRevealKey = vi.fn()
    setup(
      noteDocFixture({
        properties: [
          propertyFixture({ key: 'nested', type: 'text', raw: '\n  a: 1', issue: 'nested', declared: false }),
        ],
        entity: null,
      }),
      { onRevealKey },
    )
    expect(screen.queryByRole('textbox', { name: 'nested' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Fix in the text' }))
    expect(onRevealKey).toHaveBeenCalledWith('nested')
  })

  it('test_properties_uncertain_value_starts_empty_and_is_flagged', () => {
    setup(
      noteDocFixture({
        properties: [propertyFixture({ key: 'title', value: '⟦?⟧', raw: '"⟦?⟧"', issue: 'uncertain' })],
        entity: null,
      }),
    )
    expect(screen.getByRole('textbox', { name: 'title' })).toHaveValue('')
    expect(screen.getByText('Needs checking (⟦?⟧)')).toBeInTheDocument()
  })

  it('test_properties_patch_error_code_shown_on_its_row', async () => {
    const { api } = setup(
      noteDocFixture({ properties: [propertyFixture({ key: 'title', value: 'x', raw: '"x"' })], entity: null }),
    )
    api.set({ 'PATCH /api/notes/properties': envelope(422, 'invalid_value') })
    const input = screen.getByRole('textbox', { name: 'title' })
    fireEvent.change(input, { target: { value: 'y' } })
    fireEvent.blur(input)
    expect(await screen.findByText('The property value is not valid.')).toBeInTheDocument()
  })

  it('test_properties_link_value_sent_with_brackets_once', async () => {
    const doc = noteDocFixture({
      properties: [propertyFixture({ key: 'system', type: 'link', value: '[[SYS-001]]', raw: '"[[SYS-001]]"' })],
      entity: {
        profile_id: 'p',
        type: 'sim_input',
        label: { ko: 'd', en: 'd' },
        fields: [fieldFixture({ key: 'system', type: 'link', link_to: ['system'] })],
      },
    })
    const { api } = setup(doc)
    api.set({ 'GET /api/notes/names': json({ items: [] }) })
    const input = screen.getByRole('combobox', { name: 'system' })
    expect(input).toHaveValue('SYS-001')
    fireEvent.change(input, { target: { value: 'SYS-002' } })
    fireEvent.blur(input)
    await waitFor(() => expect(api.calls('PATCH /api/notes/properties')).toHaveLength(1))
    expect(api.last('PATCH /api/notes/properties')?.body).toEqual({
      set: [{ key: 'system', value: '[[SYS-002]]', type: 'link' }],
      remove: [],
    })
    fireEvent.blur(input)
    expect(api.calls('PATCH /api/notes/properties')).toHaveLength(1)
  })

  it('test_properties_add_property_sends_key_type_and_empty_value', async () => {
    const { api } = setup(noteDocFixture({ properties: [], fm_state: 'none', entity: null }))
    fireEvent.click(screen.getByRole('button', { name: 'Add property' }))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'tags' } })
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'list' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(api.calls('PATCH /api/notes/properties')).toHaveLength(1))
    expect(api.last('PATCH /api/notes/properties')?.body).toEqual({
      set: [{ key: 'tags', value: [], type: 'list' }],
      remove: [],
    })
  })

  it('test_properties_read_only_reason_disables_inputs', () => {
    setup(noteDocFixture(), { readOnlyReason: 'Save first' })
    expect(screen.getByRole('combobox', { name: 'Status' })).toBeDisabled()
    expect(screen.getByText('Save first')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add property' })).toBeNull()
  })

  it('test_properties_frontmatter_error_replaces_panel', () => {
    setup(noteDocFixture({ fm_state: 'error', fm_error: 'yaml_syntax', properties: [] }))
    expect(screen.getByRole('alert')).toHaveTextContent('The frontmatter is not valid YAML.')
    expect(screen.queryByRole('combobox')).toBeNull()
  })
})
