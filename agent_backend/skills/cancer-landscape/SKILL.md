---
{"name":"cancer-landscape","version":"1.0.0","description":"Summarize or compare represented cancer types by sample, cell-line, gene-pair, breakpoint, and isoform counts; use for cancer-specific atlas landscape questions.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/landscape/cancers","timeout_seconds":70,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"cancer":{"type":"string","maxLength":120},"limit":{"type":"integer","minimum":1,"maximum":25}},"required":["cancer","limit"],"additionalProperties":false},"examples":[{"question":"各癌种分别有多少 gene pair 和 isoform？","arguments":{"cancer":"","limit":20}},{"question":"Show the fusion landscape for lung cancer","arguments":{"cancer":"lung","limit":20}}],"evidence_boundaries":["Counts reflect represented database samples and cell lines.","They are not population prevalence or cancer-type enrichment tests."]}
---
# Cancer landscape

Report the represented sample and cell-line denominators with entity counts. Do not infer cancer specificity or enrichment without a designed statistical comparison.
