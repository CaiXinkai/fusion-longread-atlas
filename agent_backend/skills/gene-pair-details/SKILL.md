---
{
  "name": "gene-pair-details",
  "version": "1.0.0",
  "description": "Retrieve one exact gene pair or unambiguous fusion name with its breakpoints and sample observations, including reconstructed FFPM.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/fusions/{gene_pair_id}",
  "timeout_seconds": 20,
  "max_output_bytes": 300000,
  "parameters": {"type": "object", "properties": {"gene_pair_id": {"type": "string", "minLength": 1, "maxLength": 500}}, "required": ["gene_pair_id"], "additionalProperties": false},
  "examples": [{"question": "EML4--ALK 有哪些断点和样本证据？", "arguments": {"gene_pair_id": "EML4--ALK"}}],
  "evidence_boundaries": ["A high-confidence call is detection evidence, not clinical evidence.", "FFPM is reconstructed from support reads and mapped reads."]
}
---
# Gene-pair details

Use an exact ID from search results when possible. State that observations are at gene-pair level and label FFPM as reconstructed.
