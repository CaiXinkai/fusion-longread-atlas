---
{"name":"evidence-summary","version":"1.0.0","description":"Summarize transparent observational evidence components and tier for one gene pair, breakpoint, or isoform.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/evidence/{entity_level}/{entity_id}","timeout_seconds":70,"max_output_bytes":100000,"parameters":{"type":"object","properties":{"entity_level":{"type":"string","enum":["gene_pair","breakpoint","isoform"]},"entity_id":{"type":"string","minLength":1,"maxLength":12000}},"required":["entity_level","entity_id"],"additionalProperties":false},"examples":[{"question":"EML4-ALK的证据摘要和等级是什么？","arguments":{"entity_level":"gene_pair","entity_id":"EML4|ALK"}},{"question":"Summarize the evidence profile for this isoform ID","arguments":{"entity_level":"isoform","entity_id":"EXACT_ISOFORM_ID"}}],"evidence_boundaries":["Always present the component values with the tier.","The tier describes observational breadth and technical completeness only.","It is not pathogenicity, oncogenicity, functional validation, or clinical actionability.","Absence from tested normal data does not prove cancer specificity."]}
---
# Entity evidence summary

Report recurrence breadth, reconstructed FFPM summaries, normal-background state,
sequence/annotation completeness and the transparent observational tier. Never
present the tier as a biological or clinical score.
