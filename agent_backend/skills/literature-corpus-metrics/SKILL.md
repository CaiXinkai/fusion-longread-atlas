---
{"name":"literature-corpus-metrics","version":"1.0.0","description":"Count deduplicated relevant papers in the daily PubMed literature corpus, optionally within an inclusive publication-date range.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature/corpus-metrics","timeout_seconds":30,"max_output_bytes":100000,"parameters":{"type":"object","properties":{"date_from":{"type":["string","null"],"pattern":"^\\d{4}-\\d{2}-\\d{2}$"},"date_to":{"type":["string","null"],"pattern":"^\\d{4}-\\d{2}-\\d{2}$"}},"required":["date_from","date_to"],"additionalProperties":false},"examples":[{"question":"目前搜集了多少篇论文？","arguments":{"date_from":null,"date_to":null}},{"question":"2026-01-01 到 2026-03-31 收录多少篇论文？","arguments":{"date_from":"2026-01-01","date_to":"2026-03-31"}}],"evidence_boundaries":["Counts deduplicate by normalized DOI when present, otherwise PubMed ID.","Date bounds are inclusive and use normalized PubMed publication dates.","Relevant status is automated screening, not manual curation or experimental evidence."]}
---

# Literature corpus metrics

Use this Skill for corpus-wide paper-count questions. Do not use the literature-gene-pairs Skill to answer how many papers are indexed.
