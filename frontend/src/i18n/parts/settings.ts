// Messages of the Settings area (06 6.8). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `settings` namespace (settings.<key>).

import type { Widen } from '@/i18n/parts/types'

export const settingsEn = {
  title: 'Settings',
} as const

export const settingsKo: Widen<typeof settingsEn> = {
  title: '설정',
}
