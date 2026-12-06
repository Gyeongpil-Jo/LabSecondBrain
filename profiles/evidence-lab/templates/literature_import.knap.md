---
type: literature_import
citekey: {{ citekey | yaml }}
title: {{ title | yaml }}
{{ authors | yaml_property:"authors" }}
year: {{ year | yaml }}
venue: {{ venue | yaml }}
doi: {{ doi | yaml }}
url: {{ url | yaml }}
status: {{ status | yaml }}
---
# {{ title }}

## 서지 정보

{% if clip_description %}
- 설명: {{ clip_description }}
{% endif %}
{% if clip_published %}
- 발행일: {{ clip_published }}
{% endif %}
{% if clip_arxiv_id %}
- arXiv: {{ clip_arxiv_id }}
{% endif %}
{% if clip_pdf_url %}
- PDF: <{{ clip_pdf_url }}>
{% endif %}

## 본문

{{ clip_markdown }}
