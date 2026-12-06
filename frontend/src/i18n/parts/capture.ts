// Messages of the capture area: Quick Capture, web clip, batch import (06 7).
// Only the card for this area adds keys here; en.ts and ko.ts pick them up as the `capture` namespace (capture.<key>).

import type { Widen } from '@/i18n/parts/types'

export const captureEn = {
  title: 'Quick Capture',
} as const

export const captureKo: Widen<typeof captureEn> = {
  title: '빠른 생성',
}
