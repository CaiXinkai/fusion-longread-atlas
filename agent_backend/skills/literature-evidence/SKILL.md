---
{"name":"literature-evidence","version":"1.0.0","description":"Retrieve bounded, provenance-rich literature mentions for one direction-preserving fusion gene pair, including DOI/PMID, evidence sentence, licence, filtering status and source version.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature/{gene_pair_id}","timeout_seconds":30,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"gene_pair_id":{"type":"string","minLength":3,"maxLength":120},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["gene_pair_id","limit"],"additionalProperties":false},"examples":[{"question":"BCR-ABL1有哪些文献证据？","arguments":{"gene_pair_id":"BCR|ABL1","limit":25}},{"question":"Show source sentences mentioning EML4-ALK","arguments":{"gene_pair_id":"EML4|ALK","limit":25}}],"evidence_boundaries":["LITERATURE_MENTION is a source mention, not proof of presence, function, pathogenicity or clinical actionability.","AUTO_KEEP_MENTION is rule-filtered and not human reviewed.","Preserve DOI/PMID, sentence, source version and per-record licence."]}
---
# Literature evidence

Return the exact direction-preserving gene pair and cite the returned source
record and evidence sentence. Clearly distinguish human-reviewed decisions from
`AUTO_KEEP_MENTION`. Never upgrade a mention into functional, pathogenic,
causal, diagnostic or clinical evidence.
