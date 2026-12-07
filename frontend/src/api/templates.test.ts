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
const FORM = { kind: 'entity', id: 'sample' } as const

const cases: (RouteExpectation & { name: string })[] = [
  { name: 'get_templates_calls_templates', route: 'GET /api/templates', call: () => getTemplates() },
  {
    name: 'get_form_sends_kind_and_id',
    route: 'GET /api/templates/form',
    call: () => getForm({ kind: 'action', id: 'set_device_status' }),
    query: { kind: 'action', id: 'set_device_status' },
  },
  {
    name: 'get_link_options_posts_request',
    route: 'POST /api/templates/link-options',
    call: () => getLinkOptions({ form: FORM, field: 'device', values: { a: 1 }, q: 'D', limit: 10 }),
    body: { form: FORM, field: 'device', values: { a: 1 }, q: 'D', limit: 10 },
  },
  {
    name: 'preview_render_posts_render_request',
    route: 'POST /api/templates/preview',
    call: () => previewRender({ form: FORM, values: { technique: 'Raman' } }),
    body: { form: FORM, values: { technique: 'Raman' } },
  },
  {
    name: 'render_template_create_sends_no_if_match',
    route: 'POST /api/templates/render',
    call: () => renderTemplate({ form: FORM, name: 'S-1', values: {} }),
    body: { form: FORM, name: 'S-1', values: {} },
  },
  {
    name: 'render_template_patch_sends_if_match',
    route: 'POST /api/templates/render',
    call: () => renderTemplate({ form: { kind: 'action', id: 'set_device_status' }, values: {}, target: 'D-1' }, SHA),
    body: { form: { kind: 'action', id: 'set_device_status' }, values: {}, target: 'D-1' },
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
    const file = new Blob(['name,technique\nS-1,Raman\n'], { type: 'text/csv' })
    const request = await expectRoute({
      route: 'POST /api/templates/batch/preview',
      call: () =>
        previewBatch({ file, fileName: 'rows.csv', entity: 'sample', format: 'csv', columnMap: { technique: null } }),
    })
    const form = request.body as FormData
    expect(form).toBeInstanceOf(FormData)
    expect((form.get('file') as File).name).toBe('rows.csv')
    expect(form.get('entity')).toBe('sample')
    expect(form.get('format')).toBe('csv')
    expect(form.get('column_map')).toBe('{"technique":null}')
    expect(request.headers.get('Content-Type')).toBeNull()
  })
})
