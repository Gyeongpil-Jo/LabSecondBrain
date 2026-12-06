// Messages of the Tables area (06 6.5, 9). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `tables` namespace (tables.<key>).

import type { Widen } from '@/i18n/parts/types'

export const tablesEn = {
  title: 'Tables',
} as const

export const tablesKo: Widen<typeof tablesEn> = {
  title: '표',
}
