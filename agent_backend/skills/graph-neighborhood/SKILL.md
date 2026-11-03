---
{"name":"graph-neighborhood","version":"1.1.0","description":"Query a bounded evidence-graph neighborhood with explicit nodes, edge records, neighborhood annotations and observational evidence summary.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/graph/{entity_type}/{entity_id}","timeout_seconds":70,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"entity_type":{"type":"string","enum":["gene","gene_pair","breakpoint","isoform","cancer","cell_line"]},"entity_id":{"type":"string","minLength":1,"maxLength":12000},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["entity_type","entity_id","limit"],"additionalProperties":false},"examples":[{"question":"查看 EML4-ALK 的证据图谱关系明细","arguments":{"entity_type":"gene_pair","entity_id":"EML4|ALK","limit":50}},{"question":"Show the evidence graph around ALK","arguments":{"entity_type":"gene","entity_id":"ALK","limit":50}}],"evidence_boundaries":["Gene-pair queries expand at most two hops; all other entity types remain one-hop queries.","Connectivity records hierarchy, represented observations or versioned imported annotations.","Connectivity is not causal, functional, pathogenic or clinical evidence.","Annotation status distinguishes not imported from absent in the returned neighborhood; neither is a biological negative."]}
---
# Evidence graph neighborhood

Return explicit nodes and edge records with provenance. Gene-pair queries may
expand to breakpoint and isoform children, but stop at two hops and at the
requested edge limit; other entities remain one-hop queries.

The answer must show the returned relationships rather than only counting
provenance categories. It must also distinguish annotations attached directly
to the centre node from annotations on returned neighboring nodes, and report
whether annotations were not imported or merely absent from this neighborhood.
When present, include the observational evidence, structural and normal-
background summaries. Direct users who want a narrative synthesis to the
`research-brief` Skill.
