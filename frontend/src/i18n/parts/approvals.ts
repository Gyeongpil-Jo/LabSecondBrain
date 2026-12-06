// Messages of the Approvals area (06 6.4). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `approvals` namespace (approvals.<key>).

import type { Widen } from '@/i18n/parts/types'

export const approvalsEn = {
  title: 'Approvals',
} as const

export const approvalsKo: Widen<typeof approvalsEn> = {
  title: '승인',
}
