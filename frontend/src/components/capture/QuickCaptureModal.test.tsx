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
  entity: 'sim_run',
  title: { ko: '새 런', en: 'New run' },
  name_input: null,
  target: null,
  fields: [
    field({ key: 'system', type: 'link', widget: 'note', link_to: ['system'], name_token: true, required: true }),
    field({
      key: 'input',
      type: 'link',
      widget: 'note',
      link_to: ['sim_input'],
      dynamic_options: true,
      dynamic_default: true,
    }),
    field({ key: 'date', type: 'date', widget: 'date', default: '2026-12-06', name_token: true }),
  ],
}

const SYSTEM: FormSchema = {
  form: { kind: 'entity', id: 'system' },
  action: 'create',
  entity: 'system',
  title: { ko: '계', en: 'System' },
  name_input: { example: 'SYS-003', pattern: null },
  target: null,
  fields: [
    field({ key: 'composition', required: true }),
    field({ key: 'force_field', required: true }),
    field({ key: 'tags', type: 'list', widget: 'list' }),
  ],
}

const SET_STATUS: FormSchema = {
  form: { kind: 'action', id: 'set_system_status' },
  action: 'patch',
  entity: 'system',
  title: { ko: '계 상태 바꾸기', en: 'Set system status' },
  name_input: null,
  target: { entity: 'system', filter: 'status != retired' },
  fields: [
    field({
      key: 'status',
      type: 'enum',
      widget: 'select',
      values: [
        { value: 'in_use', label: { ko: '사용 중', en: 'In use' } },
        { value: 'retired', label: { ko: '퇴역', en: 'Retired' } },
      ],
    }),
    field({ key: 'retire_reason' }),
  ],
}

const SIM_RUN: FormSchema = {
  form: { kind: 'entity', id: 'sim_run' },
  action: 'create',
  entity: 'sim_run',
  title: { ko: '시뮬레이션 런', en: 'Simulation run' },
  name_input: null,
  target: null,
  fields: [
    field({
      key: 'kind',
      type: 'enum',
      widget: 'select',
      name_token: true,
      required: true,
      values: [{ value: 'md', label: { ko: 'md', en: 'md' } }],
    }),
    field({ key: 'host' }),
  ],
}

const TEMPLATES: TemplatesInfo = {
  profile_id: 'computational-sim',
  entities: [
    {
      type: 'system',
      label: { ko: '계', en: 'System' },
      template: 'system.knap.md',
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
  quick_actions: [{ id: 'new_run', title: { ko: '새 런', en: 'New run' }, action: 'create', entity: 'sim_run' }],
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
  if (request.field === 'system') {
    return {
      options: [
        { name: 'SYS-001', path: '17_Systems/SYS-001.md', title: 'SYS-001', type: 'system', status: 'in_use' },
        // A note without a title: the server sends title null (note_creation.LinkOption).
        { name: 'SYS-002', path: '17_Systems/SYS-002.md', title: null, type: 'system', status: 'in_use' },
      ],
      preferred: [],
      default: null,
    }
  }
  const system = request.values.system
  return {
    options: ['INP-261110-01', 'INP-261110-02', 'INP-261110-03'].map((name) => ({
      name,
      path: `18_Sim_Inputs/${name}.md`,
      title: name,
      type: 'sim_input',
      status: null,
    })),
    preferred: [],
    default: system === 'SYS-001' ? 'INP-261110-01' : system === 'SYS-002' ? 'INP-261110-03' : null,
  }
}

function formRoute(req: RecordedRequest) {
  const id = req.query.get('id')
  if (id === 'new_run') return json(NEW_RUN)
  if (id === 'system') return json(SYSTEM)
  if (id === 'set_system_status') return json(SET_STATUS)
  if (id === 'sim_run') return json(SIM_RUN)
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

const RUN_PREVIEW = preview({ name: 'SIM-261206-01', path: '25_Sim_Runs/SIM-261206-01.md' })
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
    const system = await screen.findByLabelText(/^system/)
    const input = screen.getByLabelText(/^input/)
    await waitFor(() => expect(within(system).getByRole('option', { name: /SYS-001/ })).toBeInTheDocument(), WAIT)
    expect(within(system).getByRole('option', { name: 'SYS-002 · in_use' })).toBeInTheDocument()

    // Untouched: the server default for the chosen system goes in.
    await userEvent.selectOptions(system, 'SYS-001')
    await waitFor(() => expect(input).toHaveValue('INP-261110-01'), WAIT)

    // Touched: a later default for another system does not replace the person's choice.
    await userEvent.selectOptions(input, 'INP-261110-02')
    await userEvent.selectOptions(system, 'SYS-002')
    await waitFor(
      () =>
        expect(
          api
            .calls('POST /api/templates/link-options')
            .some(
              (req) =>
                (req.body as LinkOptionsRequest).field === 'input' &&
                (req.body as LinkOptionsRequest).values.system === 'SYS-002',
            ),
        ).toBe(true),
      WAIT,
    )
    await waitFor(() => expect(previewBodies(api).some((body) => body.values.system === 'SYS-002')).toBe(true), WAIT)
    const last = previewBodies(api)
      .filter((body) => body.values.system === 'SYS-002')
      .at(-1)
    expect(last?.values.input).toBe('INP-261110-02')
    expect(input).toHaveValue('INP-261110-02')
    // The input request carries the other values but not its own.
    const inputRequest = api
      .calls('POST /api/templates/link-options')
      .map((req) => req.body as LinkOptionsRequest)
      .find((body) => body.field === 'input')
    expect(inputRequest?.values).not.toHaveProperty('input')
  })

  it('test_quick_capture_preview_warns_filled_keys', async () => {
    const api = setup({
      'POST /api/templates/preview': json(
        preview({ name: 'SYS-003', path: '17_Systems/SYS-003.md', filled_keys: ['composition', 'force_field'] }),
      ),
    })
    renderModal({ form: { kind: 'entity', id: 'system' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'SYS-003')
    expect(
      await screen.findByText('2 required values will be filled with ⟦?⟧: composition, force_field', undefined, WAIT),
    ).toBeInTheDocument()
    expect(screen.getByText('17_Systems/SYS-003.md')).toBeInTheDocument()
    // Empty required fields do not block creating (D-05).
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create' })).toBeEnabled(), WAIT)
    await waitFor(() => expect(previewBodies(api).at(-1)?.name).toBe('SYS-003'), WAIT)
    expect(previewBodies(api).at(-1)).toEqual({
      form: SYSTEM.form,
      name: 'SYS-003',
      values: { composition: '', force_field: '', tags: [] },
    })
  })

  it('test_quick_capture_preview_warnings_use_capture_messages_and_keep_unknown_raw', async () => {
    initUi({ language: 'ko' })
    setup({
      'POST /api/templates/preview': json(
        preview({ warnings: ['1:8 INVALID_FILTER_INPUT: Could not parse "bogus" as a date', 'NEW_KNAP_WARNING'] }),
      ),
    })
    renderModal({ form: { kind: 'entity', id: 'system' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/노트 이름/), 'SYS-9')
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
    renderModal({ form: { kind: 'entity', id: 'system' }, onClose: () => {} })
    await screen.findByLabelText(/Note name/)
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()
  })

  it('test_quick_capture_empty_name_token_sends_no_preview_until_filled', async () => {
    const api = setup({ 'POST /api/templates/preview': json(RUN_PREVIEW) })
    renderModal({ form: { kind: 'entity', id: 'sim_run' }, onClose: () => {} })
    const kind = await screen.findByLabelText(/^kind/)
    await previewDelayPassed()
    expect(api.calls('POST /api/templates/preview')).toHaveLength(0)
    expect(screen.getByText(NAME_TOKEN_HINT)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()

    await userEvent.selectOptions(kind, 'md')
    expect(await screen.findByText(RUN_PREVIEW.path, undefined, WAIT)).toBeInTheDocument()
    expect(previewBodies(api)).toEqual([{ form: SIM_RUN.form, values: { kind: 'md', host: '' } }])
    expect(screen.queryByText(NAME_TOKEN_HINT)).toBeNull()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create' })).toBeEnabled(), WAIT)
  })

  it('test_quick_capture_name_token_emptied_again_sends_no_preview_and_hides_the_old_one', async () => {
    const api = setup({ 'POST /api/templates/preview': json(RUN_PREVIEW) })
    renderModal({ form: { kind: 'entity', id: 'sim_run' }, onClose: () => {} })
    const kind = await screen.findByLabelText(/^kind/)
    await userEvent.selectOptions(kind, 'md')
    expect(await screen.findByText(RUN_PREVIEW.path, undefined, WAIT)).toBeInTheDocument()

    await userEvent.selectOptions(kind, '')
    await previewDelayPassed()
    expect(previewBodies(api).map((body) => body.values.kind)).toEqual(['md'])
    expect(screen.queryByText(RUN_PREVIEW.path)).toBeNull()
    expect(screen.getByText(NAME_TOKEN_HINT)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled()
  })

  it('test_quick_capture_create_opens_note_and_reports_filled_keys', async () => {
    const result: RenderResult = {
      op: 'create',
      path: '17_Systems/SYS-003.md',
      name: 'SYS-003',
      sha256: 'a'.repeat(64),
      filled_keys: ['composition'],
      auto_filled: [],
      warnings: [],
    }
    const api = setup({ 'POST /api/templates/render': json(result, { status: 201 }) })
    const onClose = vi.fn()
    const rendered = renderModal({ form: { kind: 'entity', id: 'system' }, onClose })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'SYS-003')
    await userEvent.type(screen.getByLabelText(/^tags/), 'apoe{Enter}')
    const create = screen.getByRole('button', { name: 'Create' })
    await waitFor(() => expect(create).toBeEnabled(), WAIT)
    await userEvent.click(create)
    await waitFor(() => expect(onClose).toHaveBeenCalled(), WAIT)
    expect(api.last('POST /api/templates/render')?.body).toEqual({
      form: SYSTEM.form,
      name: 'SYS-003',
      values: { composition: '', force_field: '', tags: ['apoe'] },
    })
    expect(api.last('POST /api/templates/render')?.headers.get('If-Match')).toBeNull()
    expect(rendered.router.state.location.pathname).toBe('/workspace')
    expect(rendered.router.state.location.search).toContain(encodeURIComponent(result.path))
    expect(getUi().notices.at(-1)?.text).toBe('1 required values were saved as ⟦?⟧: composition')
  })

  it('test_quick_capture_name_conflict_attaches_to_name_input', async () => {
    setup({ 'POST /api/templates/render': envelope(409, 'name_conflict', { details: { path: 'x.md' } }) })
    renderModal({ form: { kind: 'entity', id: 'system' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'SYS-9')
    const create = screen.getByRole('button', { name: 'Create' })
    await waitFor(() => expect(create).toBeEnabled(), WAIT)
    await userEvent.click(create)
    const alert = await screen.findByText('A note with this name already exists.')
    expect(alert.id).toBe('capture-name-error')
  })

  it('test_quick_capture_form_code_attaches_to_details_field', async () => {
    setup({
      'POST /api/templates/preview': envelope(422, 'unknown_link_target', { details: { field: 'composition' } }),
    })
    renderModal({ form: { kind: 'entity', id: 'system' }, onClose: () => {} })
    await userEvent.type(await screen.findByLabelText(/Note name/), 'SYS-9')
    const message = await screen.findByText('The linked note does not exist or has the wrong type.', undefined, WAIT)
    expect(message.closest('[data-field]')?.getAttribute('data-field')).toBe('composition')
  })

  it('test_quick_action_patch_prefills_open_note_and_sends_if_match', async () => {
    const sha = 'b'.repeat(64)
    const note = {
      path: '17_Systems/SYS-001.md',
      name: 'SYS-001',
      sha256: sha,
      type: 'system',
    } as NoteDoc
    const result: RenderResult = {
      op: 'patch',
      path: note.path,
      name: note.name,
      sha256: 'c'.repeat(64),
      filled_keys: ['retire_reason'],
      auto_filled: [],
      warnings: [],
    }
    const api = setup({
      'GET /api/notes/file': json(note),
      'POST /api/templates/render': json(result),
    })
    const onClose = vi.fn()
    renderModal(
      { form: { kind: 'action', id: 'set_system_status' }, onClose },
      `/workspace?path=${encodeURIComponent(note.path)}`,
    )
    const target = await screen.findByRole('combobox', { name: 'Target note (system)' })
    await waitFor(() => expect(target).toHaveValue('SYS-001'), WAIT)
    await userEvent.selectOptions(screen.getByLabelText(/^status/), 'retired')
    const apply = screen.getByRole('button', { name: 'Apply' })
    await waitFor(() => expect(apply).toBeEnabled(), WAIT)
    await userEvent.click(apply)
    await waitFor(() => expect(onClose).toHaveBeenCalled(), WAIT)
    const sent = api.last('POST /api/templates/render')
    expect(sent?.headers.get('If-Match')).toBe(`"${sha}"`)
    expect(sent?.body).toEqual({
      form: SET_STATUS.form,
      values: { status: 'retired', retire_reason: '' },
      target: note.path,
    })
    expect(getUi().notices.map((notice) => notice.text)).toContain('1 required values were saved as ⟦?⟧: retire_reason')
  })
})
