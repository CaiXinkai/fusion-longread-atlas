---
{"name":"splice-landscape","version":"1.0.0","description":"Summarize fusion isoform splice-type classes across all represented cancers or within a cancer filter.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/landscape/splicing","timeout_seconds":70,"max_output_bytes":150000,"parameters":{"type":"object","properties":{"cancer":{"type":"string","maxLength":120}},"required":["cancer"],"additionalProperties":false},"examples":[{"question":"数据库的 fusion isoform 剪接类型分布如何？","arguments":{"cancer":""}},{"question":"Summarize splice classes in lung cancer","arguments":{"cancer":"lung"}}],"evidence_boundaries":["Splice types are atlas pipeline classifications.","Counts are observations, not experimental full-length validation."]}
---
# Fusion splice landscape

Report splice-type definitions only as pipeline classifications and include the cancer filter when one was used.
