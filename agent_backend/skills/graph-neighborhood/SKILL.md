---
{"name":"graph-neighborhood","version":"1.0.0","description":"Query the bounded fusion/isoform evidence-graph neighborhood of one gene, gene pair, breakpoint, isoform, cancer or cell line.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/graph/{entity_type}/{entity_id}","timeout_seconds":70,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"entity_type":{"type":"string","enum":["gene","gene_pair","breakpoint","isoform","cancer","cell_line"]},"entity_id":{"type":"string","minLength":1,"maxLength":12000},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["entity_type","entity_id","limit"],"additionalProperties":false},"examples":[{"question":"查看 EML4-ALK 的证据图谱关系","arguments":{"entity_type":"gene_pair","entity_id":"EML4|ALK","limit":50}},{"question":"Show the evidence graph around ALK","arguments":{"entity_type":"gene","entity_id":"ALK","limit":50}}],"evidence_boundaries":["Connectivity records hierarchy, represented observations or versioned imported annotations.","Connectivity is not causal, functional, pathogenic or clinical evidence.","Missing annotation edges mean not imported or not represented, not biological absence."]}
---
# Evidence graph neighborhood

Return a bounded one-hop neighborhood with provenance. Separate core hierarchy,
sample observation and external annotation edges in the explanation.
