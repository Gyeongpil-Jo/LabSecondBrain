import {
  commitBatch,
  getForm,
  getLinkOptions,
  getTemplates,
  previewBatch,
  previewRender,
  renderTemplate,
  validateTemplate,
} from '@/api/templates'
import { expectRoute, type RouteExpectation } from '@/test/api'

const SHA = 'a'.repeat(64)
const FORM = { kind: 'entity', id: 'system' } as const

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_templates_calls_templates', route: 'GET /api/templates', call: () => getTemplates() },
  {
    name: 'get_form_sends_kind_and_id',
    route: 'GET /api/templates/form',
    call: () => getForm({ kind: 'action', id: 'set_system_status' }),
    query: { kind: 'action', id: 'set_system_status' },
  },
  {
    name: 'get_link_options_posts_request',
    route: 'POST /api/templates/link-options',
    call: () => getLinkOptions({ form: FORM, field: 'system', values: { a: 1 }, q: 'SYS', limit: 10 }),
    body: { form: FORM, field: 'system', values: { a: 1 }, q: 'SYS', limit: 10 },
  },
  {
    name: 'preview_render_posts_render_request',
    route: 'POST /api/templates/preview',
    call: () => previewRender({ form: FORM, values: { kind: 'md' } }),
    body: { form: FORM, values: { kind: 'md' } },
  },
  {
    name: 'render_template_create_sends_no_if_match',
    route: 'POST /api/templates/render',
    call: () => renderTemplate({ form: FORM, name: 'SYS-003', values: {} }),
    body: { form: FORM, name: 'SYS-003', values: {} },
  },
  {
    name: 'render_template_patch_sends_if_match',
    route: 'POST /api/templates/render',
    call: () =>
      renderTemplate({ form: { kind: 'action', id: 'set_system_status' }, values: {}, target: 'SYS-001' }, SHA),
    body: { form: { kind: 'action', id: 'set_system_status' }, values: {}, target: 'SYS-001' },
    ifMatch: SHA,
  },
  {
    name: 'commit_batch_sends_job_id_and_skip_invalid',
    route: 'POST /api/templates/batch',
    call: () => commitBatch('imp-1', true),
    body: { job_id: 'imp-1', skip_invalid: true },
  },
  {
    name: 'validate_template_posts_text',
    route: 'POST /api/templates/validate',
    call: () => validateTemplate('{{ x }}'),
    body: { text: '{{ x }}' },
  },
]

describe('templates api', () => {
  it.each(cases)('test_$name', async (expected) => {
    await expectRoute(expected)
  })

  it('test_preview_batch_sends_multipart_with_json_column_map', async () => {
    const file = new Blob(['name,force_field\nSYS-003,CHARMM36m\n'], { type: 'text/csv' })
    const request = await expectRoute({
      route: 'POST /api/templates/batch/preview',
      call: () =>
        previewBatch({ file, fileName: 'rows.csv', entity: 'system', format: 'csv', columnMap: { force_field: null } }),
    })
    const form = request.body as FormData
    expect(form).toBeInstanceOf(FormData)
    expect((form.get('file') as File).name).toBe('rows.csv')
    expect(form.get('entity')).toBe('system')
    expect(form.get('format')).toBe('csv')
    expect(form.get('column_map')).toBe('{"force_field":null}')
    expect(request.headers.get('Content-Type')).toBeNull()
  })
})
