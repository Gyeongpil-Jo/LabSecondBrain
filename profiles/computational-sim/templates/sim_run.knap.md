---
type: sim_run
input: {{ input | wikilink | yaml }}
date: {{ date | yaml }}
kind: {{ kind | yaml }}
host: {{ host | yaml }}
job_id: {{ job_id | yaml }}
walltime_h: {{ walltime_h | yaml }}
data_path: {{ data_path | yaml }}
observable: {{ observable | yaml }}
obs_mean:
obs_std:
obs_drift:
obs_sem:
equil_time:
status: {{ status | yaml }}
quality: {{ quality | yaml }}
---
# {{ note_name }}

## 실행 기록

## 메모
