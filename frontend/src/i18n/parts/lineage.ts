// Messages of the Lineage area (06 6.6, 8). Only the card for this area adds keys here;
// en.ts and ko.ts pick them up as the `lineage` namespace (lineage.<key>).
// The namespace also holds one message per lineage code (01 5), looked up with
// codeMessage(language, 'lineage', code); new screen keys must not reuse a code name.

import type { LineageCode } from '@/api/codes'
import type { Widen } from '@/i18n/parts/types'

/** lineage.<code>: 01 5. */
const lineageCodesEn = {
  missing_parent: 'A required parent link is empty.',
  broken_parent: 'The parent note does not exist.',
  wrong_parent_type: 'The parent note has the wrong type.',
  bad_cardinality: 'A single-value link holds a list.',
  inverse_mismatch: 'The reverse link list does not match the child links.',
  required_field_missing: 'A required field is empty.',
  enum_violation: 'A value is not in the allowed list.',
  name_pattern_mismatch: 'The note name does not match the id pattern.',
  no_plugin: 'No analysis plugin handles this note.',
} as const satisfies Record<LineageCode, string>

const lineageCodesKo: Widen<typeof lineageCodesEn> = {
  missing_parent: '필수 부모 링크가 비어 있습니다.',
  broken_parent: '부모 노트가 없습니다.',
  wrong_parent_type: '부모 노트의 타입이 맞지 않습니다.',
  bad_cardinality: '값이 하나인 링크에 목록이 있습니다.',
  inverse_mismatch: '역참조 목록이 실제 자식 링크와 다릅니다.',
  required_field_missing: '필수 필드가 비어 있습니다.',
  enum_violation: '허용 목록에 없는 값입니다.',
  name_pattern_mismatch: '노트 이름이 id 형식에 맞지 않습니다.',
  no_plugin: '이 노트를 맡는 분석 플러그인이 없습니다.',
}

export const lineageEn = {
  ...lineageCodesEn,
  title: 'Lineage',
} as const

export const lineageKo: Widen<typeof lineageEn> = {
  ...lineageCodesKo,
  title: '계보',
}
