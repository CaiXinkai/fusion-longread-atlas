---
{"name":"literature-gene-pairs","version":"1.0.0","description":"List fusion gene pairs represented in the imported literature corpus with bounded annotation and source-record counts.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature-gene-pairs","timeout_seconds":30,"max_output_bytes":300000,"parameters":{"type":"object","properties":{"limit":{"type":"integer","minimum":1,"maximum":500}},"required":["limit"],"additionalProperties":false},"examples":[{"question":"目前的文献涉及哪些基因对？","arguments":{"limit":100}}],"evidence_boundaries":["Counts are imported annotations and source records, not independent experiments.","Absence from the imported corpus is not evidence of literature absence.","Preserve the corpus and release scope when reporting coverage."]}
---

# Literature gene-pair coverage

Use this Skill for corpus-level questions asking which fusion gene pairs are represented in imported literature. Do not require a single fusion entity.
