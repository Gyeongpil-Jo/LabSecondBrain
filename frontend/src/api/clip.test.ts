import { CLIP_TIMEOUT_MS, previewClip, saveClip } from '@/api/clip'
import { CLIENT_TIMEOUT } from '@/api/client'
import { expectRoute, hang, mockApi } from '@/test/api'

describe('clip api', () => {
  it('test_preview_clip_posts_url', async () => {
    await expectRoute({
      route: 'POST /api/clip/preview',
      call: () => previewClip('https://arxiv.org/abs/2401.00001'),
      body: { url: 'https://arxiv.org/abs/2401.00001' },
    })
  })

  it('test_save_clip_posts_target_and_overrides', async () => {
    const request = { clip_id: 'c1', target: 'literature', overrides: { citekey: 'kim2024jj', year: 2024 } } as const
    await expectRoute({ route: 'POST /api/clip/save', call: () => saveClip(request), body: request })
  })

  it('test_preview_clip_times_out_after_thirty_seconds', async () => {
    vi.useFakeTimers()
    try {
      mockApi({ 'POST /api/clip/preview': hang() })
      const outcome = previewClip('https://example.org').catch((error: unknown) => error)
      await vi.advanceTimersByTimeAsync(CLIP_TIMEOUT_MS)
      expect(await outcome).toMatchObject({ code: CLIENT_TIMEOUT })
    } finally {
      vi.useRealTimers()
    }
  })
})
