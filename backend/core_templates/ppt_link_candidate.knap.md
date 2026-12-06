---
type: ppt_link_candidate
decision: {{ decision }}
link_method: {{ link_method | yaml }}
slide_number: {{ slide_number | yaml }}
evidence_sentence: {{ evidence_sentence | yaml }}
target_note: {{ target_note | yaml }}
reason: {{ reason | yaml }}
confidence: {{ confidence | yaml }}
invalidated: {{ invalidated | yaml }}
slide_hash: {{ slide_hash | yaml }}
source_path: {{ source_path | yaml }}
source_sha256: {{ source_sha256 | yaml }}
content_hash: {{ content_hash | yaml }}
---
# 연결 후보: {{ deck_name }} · Slide {{ slide_label }}

- 대상: {{ target_span }}
- 근거 문장: {{ evidence_span }}
{% if reason_span %}
- 이유(모델 출력): {{ reason_span }}
{% endif %}
{# The link candidate file of docs 03 5.3. Variables come from
   backend.core.ppt_format.candidate_variables(); serialise_candidate() writes the
   same bytes. The *_span values are one-line code spans, so nothing from a slide
   or a model becomes a link. VaultWriter adds generated_by and body_sha256. #}