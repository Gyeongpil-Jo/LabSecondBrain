// Messages of the Overview area (06 6.3). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `overview` namespace (overview.<key>).

import type { Widen } from '@/i18n/parts/types'

export const overviewEn = {
  title: 'Overview',
} as const

export const overviewKo: Widen<typeof overviewEn> = {
  title: '개요',
}
