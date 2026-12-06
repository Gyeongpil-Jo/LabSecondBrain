---
type: cooldown
fridge: {{ fridge | yaml }}
base_T: {{ base_T | yaml }}
{{ devices | wikilink | yaml_property:"devices" }}
{{ wiring | yaml_property:"wiring" }}
date_start: {{ date_start | yaml }}
date_end: {{ date_end | yaml }}
---
# {{ note_name }}

## 진행 기록

## 메모
