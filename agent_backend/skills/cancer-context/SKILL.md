---
{"name":"cancer-context","version":"1.0.0","description":"Summarize one represented cancer label, including sample and cell-line coverage, recurrent gene pairs and release-restricted observations.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/research/cancers/{cancer}/context","timeout_seconds":70,"max_output_bytes":120000,"parameters":{"type":"object","properties":{"cancer":{"type":"string","minLength":2,"maxLength":120},"limit":{"type":"integer","minimum":1,"maximum":25}},"required":["cancer","limit"],"additionalProperties":false},"examples":[{"question":"概括 LUAD 的融合背景，列出前10个复发 gene pair","arguments":{"cancer":"LUAD","limit":10}},{"question":"Give the represented fusion context for LUAD","arguments":{"cancer":"LUAD","limit":10}}],"evidence_boundaries":["Database-restricted is not biological cancer specificity.","Counts are not population prevalence or enrichment.","Report represented sample and cell-line denominators."]}
---
# Cancer context

Describe the represented database context for an exact cancer label and preserve
the distinction between release-restricted observations and cancer specificity.
