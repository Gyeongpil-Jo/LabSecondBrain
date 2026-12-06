// Messages of the Editor area (06 5). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `editor` namespace (editor.<key>).

import type { Widen } from '@/i18n/parts/types'

export const editorEn = {
  title: 'Editor',
} as const

export const editorKo: Widen<typeof editorEn> = {
  title: '에디터',
}
