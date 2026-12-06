// Messages of the Workspace area (06 6.2). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `workspace` namespace (workspace.<key>).

import type { Widen } from '@/i18n/parts/types'

export const workspaceEn = {
  title: 'Workspace',
} as const

export const workspaceKo: Widen<typeof workspaceEn> = {
  title: '작업 공간',
}
