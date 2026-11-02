---
{"name":"research-brief","version":"1.0.0","description":"Build a bounded research brief for one direction-preserving fusion gene pair, integrating observational evidence, cancer contexts, cell lines, structure and normal background.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/research/gene-pairs/{gene_pair_id}/brief","timeout_seconds":70,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"gene_pair_id":{"type":"string","minLength":3,"maxLength":200}} ,"required":["gene_pair_id"],"additionalProperties":false},"examples":[{"question":"给我 EML4-ALK 的研究简报","arguments":{"gene_pair_id":"EML4|ALK"}},{"question":"Summarize the research evidence for EML4-ALK","arguments":{"gene_pair_id":"EML4|ALK"}}],"evidence_boundaries":["Integrate only returned database observations.","Report cancer context, structural counts and normal-background states separately.","Do not infer pathogenicity, mechanism, functional validation, cancer specificity or clinical actionability."]}
---
# Gene-pair research brief

Produce a concise, traceable research brief. Preserve entity levels and distinguish
database observations from biological interpretation.
