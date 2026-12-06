// Messages of the Assistant area (06 6.7). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `assistant` namespace (assistant.<key>).

import type { Widen } from '@/i18n/parts/types'

export const assistantEn = {
  title: 'Assistant',
} as const

export const assistantKo: Widen<typeof assistantEn> = {
  title: '어시스턴트',
}
