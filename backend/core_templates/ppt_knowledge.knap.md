---
type: ppt_knowledge
title: {{ title | yaml }}
import_note: {{ import_note | wikilink | yaml }}
source_path: {{ source_path | yaml }}
source_sha256: {{ source_sha256 | yaml }}
content_hash: {{ content_hash | yaml }}
{{ links | wikilink | yaml_property:"links" }}
link_count: {{ link_count | yaml }}
track_b_status: {{ track_b_status | yaml }}
track_b_content_hash: {{ track_b_content_hash | yaml }}
---
# {{ deck_name }}: 지식 연결
{% if entries %}

{% endif %}
{% for entry in entries %}

## Slide {{ entry.label }} → {{ entry.target_note | wikilink }}

- 근거 슬라이드: [[{{ import_note }}#Slide {{ entry.label }}|Slide {{ entry.label }}]]
- 근거 문장: {{ entry.evidence_span }}
- 연결 방식: {{ entry.link_method }}{{ entry.candidate_suffix }}
- 원본 SHA256: `{{ entry.source_sha256 }}`
{% if entry.stale %}
- 상태: 근거 슬라이드가 바뀜
{% endif %}
{% endfor %}
{# The PPT knowledge note of docs 03 5.6. Variables come from
   backend.core.ppt_format.knowledge_note_variables(); build_knowledge_note() writes
   the same bytes. VaultWriter adds generated_by and body_sha256. #}