import { rescanPpt } from '@/api/ppt'
import { expectRoute, json } from '@/test/api'

describe('ppt api', () => {
  it('test_rescan_ppt_posts_without_body_and_returns_job', async () => {
    let result: unknown
    await expectRoute({
      route: 'POST /api/ppt/rescan',
      reply: json({ job: { id: 'j1', kind: 'ppt_rescan' } }, { status: 202 }),
      call: async () => {
        result = await rescanPpt()
      },
    })
    expect(result).toEqual({ job: { id: 'j1', kind: 'ppt_rescan' } })
  })
})
