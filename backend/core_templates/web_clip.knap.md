---
type: web_clip
title: {{ title | yaml }}
url: {{ url | yaml }}
{{ authors | yaml_property:"authors" }}
published: {{ published | yaml }}
site: {{ site | yaml }}
clipped: {{ clipped | yaml }}
generated_by: "worker:web_clipper"
---
# {{ title }}
{% if clip_markdown %}

{{ clip_markdown }}
{% endif %}
{# The inbox web clip of docs 03 7.5. Variables: title, url, authors (list),
   published, site, clipped ("YYYY-MM-DD"), clip_markdown (the extracted body,
   passed as a value and never evaluated). generated_by is a display value; an
   inbox clip has no body_sha256. #}