// Messages of the Markdown preview area (06 3). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `markdown` namespace (markdown.<key>).

import type { Widen } from '@/i18n/parts/types'

export const markdownEn = {
  title: 'Markdown preview',
} as const

export const markdownKo: Widen<typeof markdownEn> = {
  title: '마크다운 미리보기',
}
