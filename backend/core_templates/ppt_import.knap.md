---
type: ppt_import
title: {{ title | yaml }}
project: {{ project | yaml }}
target: {{ target | yaml }}
source_path: {{ source_path | yaml }}
source_sha256: {{ source_sha256 | yaml }}
content_hash: {{ content_hash | yaml }}
slide_count: {{ slide_count | yaml }}
{{ hidden_slides | yaml_property:"hidden_slides" }}
slides_rendered: {{ slides_rendered | yaml }}
render_error: {{ render_error | yaml }}
source_missing: {{ source_missing | yaml }}
{{ slide_hashes | yaml_property:"slide_hashes" }}
---
# {{ deck_name }}
{% if slides %}

{% endif %}
{% for slide in slides %}

## Slide {{ slide.label }}

{% if slide.hidden %}
> [!note] 숨김 슬라이드

{% endif %}
{% if slide.image %}
![[{{ slide.image }}]]

{% endif %}
### 텍스트

{{ slide.text_fence }}text
{{ slide.text }}
{{ slide.text_fence }}
{% if slide.notes %}

### 발표자 노트

{{ slide.notes_fence }}text
{{ slide.notes }}
{{ slide.notes_fence }}
{% endif %}
{% endfor %}
{# The PPT import note of docs 03 4.5. Variables come from
   backend.core.ppt_format.import_note_variables(); build_import_note() writes the
   same bytes and parse_import_note() reads them back. VaultWriter adds
   generated_by and body_sha256. #}