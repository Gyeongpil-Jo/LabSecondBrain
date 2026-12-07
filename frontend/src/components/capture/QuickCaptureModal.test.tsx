import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type {
  FormField,
  FormSchema,
  LinkOptions,
  LinkOptionsRequest,
  NoteDoc,
  RenderPreview,
  RenderRequest,
  RenderResult,
  TemplatesInfo,
} from '@/api/types'
import { PREVIEW_DELAY_MS, QuickCaptureModal } from '@/components/capture/QuickCaptureModal'
import { createTestQueryClient, renderWithProviders, seedShell } from '@/components/shell/testing'
import { getUi, initUi } from '@/lib/store'
import { envelope, json, mockApi, type RecordedRequest } from '@/test/api'

const WAIT = { timeout: 3_000 }

function field(overrides: Partial<FormField> & Pick<FormField, 'key'>): FormField {
  return {
    type: 'text',
    label: { ko: overrides.key, en: overrides.key },
    required: false,
    required_when: null,
    name_token: false,
    widget: 'text',
    values: null,
    unit: null,
    link_to: null,
    default: null,
    dynamic_options: false,
    dynamic_default: false,
    ...overrides,
  }
}

const NEW_RUN: FormSchema = {
  form: { kind: 'action', id: 'new_run' },
  action: 'create',
  entity: 'run',
  title: { ko: '새 런', en: 'New run' },
  name_input: null,
  target: null,
  fields: [
    field({ key: 'device', type: 'link', widget: 'note', link_to: ['device'], name_token: true, required: true }),
    field({
      key: 'cooldown',
      type: 'link',
      widget: 'note',
      link_to: ['cooldown'],
      dynamic_options: true,
      dynamic_default: true,
    }),
    field({ key: 'date', type: 'date', widget: 'date', default: '2026-12-06', name_token: true }),
  ],
}

const SAMPLE: FormSchema = {
  form: { kind: 'entity', id: 'sample' },
  action: 'create',
  entity: 'sample',
  title: { ko: '시료', en: 'Sample' },
  name_input: { example: 'S-261206-01', pattern: null },
  target: null,
  fields: [
    field({ key: 'operator', required: true }),
    field({ key: 'material', required: true }),
    field({ key: 'tags', type: 'list', widget: 'list' }),
  ],
}

const SET_STATUS: FormSchema = {
  form: { kind: 'action', id: 'set_device_status' },
  action: 'patch',
  entity: 'device',
  title: { ko: '소자 상태 바꾸기', en: 'Set device status' },
  name_input: null,
  target: { entity: 'device', filter: 'status != dead' },
  fields: [
    field({
      key: 'status',
      type: 'enum',
      widget: 'select',
      values: [
        { value: 'bonded', label: { ko: '본딩', en: 'Bonded' } },
        { value: 'dead', label: { ko: '죽음', en: 'Dead' } },
      ],
    }),
    field({ key: 'death_cause' }),
  ],
}

const MEASUREMENT: FormSchema = {
  form: { kind: 'entity', id: 'measurement' },
  action: 'create',
  entity: 'measurement',
  title: { ko: '측정', en: 'Measurement' },
  name_input: null,
  target: null,
  fields: [
    field({
      key: 'technique',
      type: 'enum',
      widget: 'select',
      name_token: true,
      required: true,
      values: [{ value: 'Raman', label: { ko: 'Raman', en: 'Raman' } }],
    }),
    field({ key: 'operator' }),
  ],
}

const TEMPLATES: TemplatesInfo = {
  profile_id: 'device-lineage-eln',
  entities: [
    {
      type: 'sample',
      label: { ko: '시료', en: 'Sample' },
      template: 'sample.knap.md',
      quick_capture: true,
      name_input: true,
    },
    {
      type: 'hidden',
      label: { ko: '숨김', en: 'Hidden' },
      template: 'h.knap.md',
      quick_capture: false,
      name_input: true,
    },
  ],
  quick_actions: [{ id: 'new_run', title: { ko: '새 런', en: 'New run' }, action: 'create', entity: 'run' }],
}

function preview(overrides: Partial<RenderPreview> = {}): RenderPreview {
  return {
    name: 'N',
    path: 'p/N.md',
    text: '---\ntype: x\n---\n',
    filled_keys: [],
    auto_filled: [],
    warnings: [],
    ...overrides,
  }
}

function linkOptions(request: LinkOptionsRequest): LinkOptions {
  if (request.field === 'device') {
    return {
      options: [
        { name: 'G-JJ-003', path: '14_Devices/G-JJ-003.md', title: 'G-JJ-003', type: 'device', status: 'bonded' },
        // A note without a title: the server sends title null (note_creation.LinkOption).
        { name: 'G-JJ-004', path: '14_Devices/G-JJ-004.md', title: null, type: 'device', status: 'bonded' },
      ],
      preferred: [],
      default: null,
    }
  }
  const device = request.values.device
  return {
    options: ['CD-1', 'CD-2', 'CD-3'].map((name) => ({
      name,
      path: `15_Cooldowns/${name}.md`,
      title: name,
      type: 'cooldown',
      status: null,
    })),
    preferred: [],
    default: device === 'G-JJ-003' ? 'CD-1' : device === 'G-JJ-004' ? 'CD-3' : null,
  }
}

function formRoute(req: RecordedRequest) {
  const id = req.query.get('id')
  if (id === 'new_run') return json(NEW_RUN)
  if (id === 'sample') return json(SAMPLE)
  if (id === 'set_device_status') return json(SET_STATUS)
  if (id === 'measurement') return json(MEASUREMENT)
  return envelope(404, 'form_not_found')
}

function setup(extra: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /api/templates': json(TEMPLATES),
    'GET /api/templates/form': formRoute,
    'POST /api/templates/link-options': (req) => json(linkOptions(req.body as LinkOptionsRequest)),
    'POST /api/templates/preview': json(preview()),
    ...extra,
  })
}

function renderModal(props: Parameters<typeof QuickCaptureModal>[0], path = '/') {
  const client = createTestQueryClient()
  seedShell(client)
  return renderWithProviders(<QuickCaptureModal {...props} />, { client, path })
}

function previewBodies(api: ReturnType<typeof mockApi>): RenderRequest[] {
  return api.calls('POST /api/templates/preview').map((req) => req.body as RenderRequest)
}

/** Longer than the preview delay, so a debounced request would have gone out. */
function previewDelayPassed(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, PREVIEW_DELAY_MS * 2))
}

const RAMAN_PREVIEW = preview({ name: 'Raman-261206-01', path: '20_Measurements/Raman/Raman-261206-01.md' })
const NAME_TOKEN_HINT = 'Fill in the note name and the fields marked as part of it.'

beforeEach(() => {
  localStorage.clear()
  initUi({ language: 'en' })
})

describe('QuickCaptureModal', () => {
  it('test_quick_capture_choice_lists_profile_actions_above_quick_capture_entities', async () => {
    const api = setup()
    renderModal({ onClose: () => {} })
    const actions = await screen.findByRole('region', { name: 'Profile actions' })
    const entities = screen.getByRole('region', { name: 'New note' })
    expect(actions.compareDocumentPosition(entities) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(entities).queryByText('Hidden')).toBeNull()
    await userEvent.click(within(actions).getByRole('button', { name: /New run/ }))
    expect(await screen.findByRole('dialog', { name: 'New run' })).toBeInTheDocument()
    expect(api.last('GET /api/templates/form')?.query.get('kind')).toBe('action')
  })

  it('test_quick_capture_default_not_overwriting_touched_field', async () => {
    const api = setup()
    renderModal({ form: { kind: 'action', id: 'new_run' }, onClose: () => {} })
    const device = await screen.findByLabelText(/^device/)
    const cooldown = screen.getByLabelText(/^cooldown/)
    await waitFor(() => expect(within(device).getByRole('option', { name: /G-JJ-003/ })).toBeInTheDocument(), WAIT)
    expect(within(device).getByRole('option', { name: 'G-JJ-004 · bonded' })).toBeInTheDocument()

    // Untouched: the server default for the chosen device goes in.
    await userEvent.selectOptions(device, 'G-JJ-003')
    await waitFor(() => expect(cooldown).toHaveValue('CD-1'), WAIT)

    // Touched: a later default for another device does not replace the person's choice.
    await userEvent.selectOptions(cooldown, 'CD-2')
    await userEvent.selectOptions(device, 'G-JJ-004')
    await waitFor(
      () =>
        expect(
          api
            .calls('POST /api/templates/link-options')
            .some(
              (req) =>
                (req.body as LinkOptionsRequest).field === 'cooldown' &&
                (req.body as LinkOptionsRequest).values.device === 'G-JJ-004',
            ),
        ).toBe(true),
      WAIT,
    )
    await waitFor(() => expect(previewBodies(api).some((body) => body.values.device === 'G-JJ-004')).toBe(true), WAIT)
    const last = previewBodies(api)
      .filter((body) => body.values.device === 'G-JJ-004')
      .at(-1)
    expect(last?.values.cooldown).toBe('CD-2')
    expect(cooldown).toHaveValue('CD-2')
    // The cooldown request carries the other values but not its own.
    const cooldownRequest = api
      .calls('POST /api/templates/link-options')
      .map((req) => req.body as LinkOptionsRequest)
      .find((body) => body.field === 'cooldown')
    expect(cooldownRequest?.values).not.toHaveProperty('cooldown')
  })

  it('test_quick_capture_preview_warns_filled_keys', async () => {
    const api = setup({
      'POST /api/templates/preview': json(
        preview({ name: 'S-261206-01', path: '10_Samples/S-261206-01.md', filled_keys: ['operator', 'material'] }),
      ),
    })
    renderModal({ form: { kind: 'entity', id: 'sample' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'S-261206-01')
    expect(
      await screen.findByText('2 required values will be filled with ⟦?⟧: operator, material', undefined, WAIT),
    ).toBeInTheDocument()
    expect(screen.getByText('10_Samples/S-261206-01.md')).toBeInTheDocument()
    // Empty required fields do not block creating (D-05).
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create' })).toBeEnabled(), WAIT)
    await waitFor(() => expect(previewBodies(api).at(-1)?.name).toBe('S-261206-01'), WAIT)
    expect(previewBodies(api).at(-1)).toEqual({
      form: SAMPLE.form,
      name: 'S-261206-01',
      values: { operator: '', material: '', tags: [] },
    })
  })

  it('test_quick_capture_preview_warnings_use_capture_messages_and_keep_unknown_raw', async () => {
    initUi({ language: 'ko' })
    setup({
      'POST /api/templates/preview': json(
        preview({ warnings: ['1:8 INVALID_FILTER_INPUT: Could not parse "bogus" as a date', 'NEW_KNAP_WARNING'] }),
      ),
    })
    renderModal({ form: { kind: 'entity', id: 'sample' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/노트 이름/), 'S-1')
    const warning = await screen.findByText(
      '1행 8열: 템플릿 필터가 값을 읽지 못해 입력한 그대로 두었습니다.',
      undefined,
      WAIT,
    )
    expect(warning).toHaveAttribute('title', '1:8 INVALID_FILTER_INPUT: Could not parse "bogus" as a date')
    expect(screen.getByText('NEW_KNAP_WARNING')).toBeInTheDocument()
  })

  it('test_quick_capture_create_disabled_until_name_given', async () => {
    setup()
    renderModal({ form: { kind: 'entity', id: 'sample' }, onClose: () => {} })
    await screen.findByLabelText(/Note name/)
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()
  })

  it('test_quick_capture_empty_name_token_sends_no_preview_until_filled', async () => {
    const api = setup({ 'POST /api/templates/preview': json(RAMAN_PREVIEW) })
    renderModal({ form: { kind: 'entity', id: 'measurement' }, onClose: () => {} })
    const technique = await screen.findByLabelText(/^technique/)
    await previewDelayPassed()
    expect(api.calls('POST /api/templates/preview')).toHaveLength(0)
    expect(screen.getByText(NAME_TOKEN_HINT)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()

    await userEvent.selectOptions(technique, 'Raman')
    expect(await screen.findByText(RAMAN_PREVIEW.path, undefined, WAIT)).toBeInTheDocument()
    expect(previewBodies(api)).toEqual([{ form: MEASUREMENT.form, values: { technique: 'Raman', operator: '' } }])
    expect(screen.queryByText(NAME_TOKEN_HINT)).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create' })).toBeEnabled(), WAIT)
  })

  it('test_quick_capture_name_token_emptied_again_sends_no_preview_and_hides_the_old_one', async () => {
    const api = setup({ 'POST /api/templates/preview': json(RAMAN_PREVIEW) })
    renderModal({ form: { kind: 'entity', id: 'measurement' }, onClose: () => {} })
    const technique = await screen.findByLabelText(/^technique/)
    await userEvent.selectOptions(technique, 'Raman')
    expect(await screen.findByText(RAMAN_PREVIEW.path, undefined, WAIT)).toBeInTheDocument()

    await userEvent.selectOptions(technique, '')
    await previewDelayPassed()
    expect(previewBodies(api).map((body) => body.values.technique)).toEqual(['Raman'])
    expect(screen.queryByText(RAMAN_PREVIEW.path)).toBeNull()
    expect(screen.getByText(NAME_TOKEN_HINT)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()
  })

  it('test_quick_capture_create_opens_note_and_reports_filled_keys', async () => {
    const result: RenderResult = {
      op: 'create',
      path: '10_Samples/S-261206-01.md',
      name: 'S-261206-01',
      sha256: 'a'.repeat(64),
      filled_keys: ['operator'],
      auto_filled: [],
      warnings: [],
    }
    const api = setup({ 'POST /api/templates/render': json(result, { status: 201 }) })
    const onClose = vi.fn()
    const rendered = renderModal({ form: { kind: 'entity', id: 'sample' }, onClose })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'S-261206-01')
    await userEvent.type(screen.getByLabelText(/^tags/), 'raman{Enter}')
    const create = screen.getByRole('button', { name: 'Create' })
    await waitFor(() => expect(create).toBeEnabled(), WAIT)
    await userEvent.click(create)
    await waitFor(() => expect(onClose).toHaveBeenCalled(), WAIT)
    expect(api.last('POST /api/templates/render')?.body).toEqual({
      form: SAMPLE.form,
      name: 'S-261206-01',
      values: { operator: '', material: '', tags: ['raman'] },
    })
    expect(api.last('POST /api/templates/render')?.headers.get('If-Match')).toBeNull()
    expect(rendered.router.state.location.pathname).toBe('/workspace')
    expect(rendered.router.state.location.search).toContain(encodeURIComponent(result.path))
    expect(getUi().notices.at(-1)?.text).toBe('1 required values were saved as ⟦?⟧: operator')
  })

  it('test_quick_capture_name_conflict_attaches_to_name_input', async () => {
    setup({ 'POST /api/templates/render': envelope(409, 'name_conflict', { details: { path: 'x.md' } }) })
    renderModal({ form: { kind: 'entity', id: 'sample' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'S-1')
    const create = screen.getByRole('button', { name: 'Create' })
    await waitFor(() => expect(create).toBeEnabled(), WAIT)
    await userEvent.click(create)
    const alert = await screen.findByText('A note with this name already exists.')
    expect(alert.id).toBe('capture-name-error')
  })

  it('test_quick_capture_form_code_attaches_to_details_field', async () => {
    setup({ 'POST /api/templates/preview': envelope(422, 'unknown_link_target', { details: { field: 'operator' } }) })
    renderModal({ form: { kind: 'entity', id: 'sample' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'S-1')
    const message = await screen.findByText('The linked note does not exist or has the wrong type.', undefined, WAIT)
    expect(message.closest('[data-field]')?.getAttribute('data-field')).toBe('operator')
  })

  it('test_quick_action_patch_prefills_open_note_and_sends_if_match', async () => {
    const sha = 'b'.repeat(64)
    const note = {
      path: '14_Devices/G-JJ-003.md',
      name: 'G-JJ-003',
      sha256: sha,
      type: 'device',
    } as NoteDoc
    const result: RenderResult = {
      op: 'patch',
      path: note.path,
      name: note.name,
      sha256: 'c'.repeat(64),
      filled_keys: ['death_cause'],
      auto_filled: [],
      warnings: [],
    }
    const api = setup({
      'GET /api/notes/file': json(note),
      'POST /api/templates/render': json(result),
    })
    const onClose = vi.fn()
    renderModal(
      { form: { kind: 'action', id: 'set_device_status' }, onClose },
      `/workspace?path=${encodeURIComponent(note.path)}`,
    )
    const target = await screen.findByRole('combobox', { name: 'Target note (device)' })
    await waitFor(() => expect(target).toHaveValue('G-JJ-003'), WAIT)
    await userEvent.selectOptions(screen.getByLabelText(/^status/), 'dead')
    const apply = screen.getByRole('button', { name: 'Apply' })
    await waitFor(() => expect(apply).toBeEnabled(), WAIT)
    await userEvent.click(apply)
    await waitFor(() => expect(onClose).toHaveBeenCalled(), WAIT)
    const sent = api.last('POST /api/templates/render')
    expect(sent?.headers.get('If-Match')).toBe(`"${sha}"`)
    expect(sent?.body).toEqual({
      form: SET_STATUS.form,
      values: { status: 'dead', death_cause: '' },
      target: note.path,
    })
    expect(getUi().notices.map((notice) => notice.text)).toContain('1 required values were saved as ⟦?⟧: death_cause')
  })
})
