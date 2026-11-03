---
{"name":"evidence-quality","version":"1.0.0","description":"Audit atlas evidence completeness: mapped-read denominators, sequence coverage, normal annotation coverage, and observation-table counts.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/evidence/quality","timeout_seconds":70,"max_output_bytes":100000,"parameters":{"type":"object","properties":{},"required":[],"additionalProperties":false},"examples":[{"question":"数据库的证据完整性怎么样？","arguments":{}},{"question":"How complete are sequence, FFPM denominator and normal annotations?","arguments":{}}],"evidence_boundaries":["Completeness is field and annotation availability, not biological accuracy.","It does not establish clinical validity."]}
---
# Evidence completeness audit

Present numerators with their relevant totals. Distinguish missing data from negative biological evidence.
