// Messages of the Markdown preview area (06 3). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `markdown` namespace (markdown.<key>).

import type { Widen } from '@/i18n/parts/types'

export const markdownEn = {
  title: 'Markdown preview',
  diagramReceiving: 'Receiving diagram…',
  showSource: 'Show source',
  errorAt: 'Line {line}, column {column}',
  errorAtLine: 'Line {line}',
  zoomIn: 'Zoom in',
  zoomOut: 'Zoom out',
  zoomReset: 'Reset zoom',
  imageMissing: 'Image not available: {name}',
  embedLink: 'Embedded file',
  unresolvedLink: 'No note with this name yet',
  loading: 'Loading…',
} as const

export const markdownKo: Widen<typeof markdownEn> = {
  title: '마크다운 미리보기',
  diagramReceiving: '다이어그램 수신 중…',
  showSource: '원문 보기',
  errorAt: '{line}번째 줄, {column}번째 열',
  errorAtLine: '{line}번째 줄',
  zoomIn: '확대',
  zoomOut: '축소',
  zoomReset: '확대 초기화',
  imageMissing: '그림을 불러올 수 없습니다: {name}',
  embedLink: '임베드한 파일',
  unresolvedLink: '이 이름의 노트가 아직 없습니다',
  loading: '불러오는 중…',
}
