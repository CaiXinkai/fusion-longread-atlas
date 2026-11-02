---
{"name":"gene-partners","version":"1.0.0","description":"Find direction-preserving fusion partners and observed fusion gene pairs for one exact gene symbol, ranked by cancer cell-line recurrence.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/genes/{gene}/partners","timeout_seconds":70,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"gene":{"type":"string","minLength":1,"maxLength":80},"limit":{"type":"integer","minimum":1,"maximum":25}},"required":["gene","limit"],"additionalProperties":false},"examples":[{"question":"ALK 有哪些融合伙伴？","arguments":{"gene":"ALK","limit":25}},{"question":"List fusion partners of EML4","arguments":{"gene":"EML4","limit":25}}],"evidence_boundaries":["Partners are exact symbol matches in direction-preserving gene pairs.","A database partner relationship is not evidence of molecular interaction or oncogenicity."]}
---
# Gene fusion partners

Name the queried gene, preserve left/right partner direction, and report cancer cell-line/sample support. Do not imply functional interaction.
