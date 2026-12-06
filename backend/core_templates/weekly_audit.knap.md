---
type: weekly_audit
date: {{ date | yaml }}
profile: {{ profile | yaml }}
pending_analysis: {{ pending_analysis | yaml }}
quality_check: {{ quality_check | yaml }}
pending_candidates: {{ pending_candidates | yaml }}
lineage_warnings: {{ lineage_warnings | yaml }}
broken_links: {{ broken_links | yaml }}
data_path_issues: {{ data_path_issues | yaml }}
orphans: {{ orphans | yaml }}
profile_issues: {{ profile_issues | yaml }}
---
# 주간 점검 {{ date }}
{% if sections %}

{% endif %}
{% for section in sections %}

## {{ section.title }} ({{ section.count }})

{% if section.items %}
{% for item in section.items %}
- {{ item }}
{% endfor %}
{% else %}
없음
{% endif %}
{% if section.more %}
- 외 {{ section.more }}건
{% endif %}
{% endfor %}
{# The weekly audit report of docs 03 6.3. Variables:
   date ("YYYY-MM-DD"), profile, the eight counts of the frontmatter, and
   sections: [{title, count, items, more}] in the 03 6.2 order. items are finished
   Markdown list texts without "- " (notes as wikilinks, paths and values as code
   spans), at most 50; more is the number left out ("외 N건"); a section without
   items prints "없음". VaultWriter adds generated_by and body_sha256. #}