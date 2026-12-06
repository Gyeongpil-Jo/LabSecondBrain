---
type: sample
date: {{ date | yaml }}
material: {{ material | yaml }}
substrate: {{ substrate | yaml }}
{{ measurements | wikilink | yaml_property:"measurements" }}
{{ projects | wikilink | yaml_property:"projects" }}
---
# {{ note_name }}

## 제작 조건

## 메모
