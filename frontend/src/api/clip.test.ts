import { CLIP_SERVER_MAX_MS, CLIP_TIMEOUT_MS, previewClip, saveClip } from '@/api/clip'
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

  it('test_preview_clip_waits_past_the_servers_forty_seconds_then_times_out', async () => {
    vi.useFakeTimers()
    try {
      mockApi({ 'POST /api/clip/preview': hang() })
      let settled = false
      const outcome = previewClip('https://arxiv.org/abs/2401.00001')
        .catch((error: unknown) => error)
        .finally(() => {
          settled = true
        })
      // arXiv: two fetches of 20 s each on the server (03 7.4); the client must still be waiting.
      await vi.advanceTimersByTimeAsync(CLIP_SERVER_MAX_MS)
      expect(settled).toBe(false)
      expect(CLIP_TIMEOUT_MS).toBeGreaterThan(CLIP_SERVER_MAX_MS)
      await vi.advanceTimersByTimeAsync(CLIP_TIMEOUT_MS - CLIP_SERVER_MAX_MS)
      expect(await outcome).toMatchObject({ code: CLIENT_TIMEOUT })
    } finally {
      vi.useRealTimers()
    }
  })

  it('test_save_clip_uses_the_same_timeout', async () => {
    vi.useFakeTimers()
    try {
      mockApi({ 'POST /api/clip/save': hang() })
      const outcome = saveClip({ clip_id: 'c1', target: 'inbox' }).catch((error: unknown) => error)
      await vi.advanceTimersByTimeAsync(CLIP_TIMEOUT_MS)
      expect(await outcome).toMatchObject({ code: CLIENT_TIMEOUT })
    } finally {
      vi.useRealTimers()
    }
  })
})
