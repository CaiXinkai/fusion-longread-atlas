---
{
  "name": "fusion-abundance",
  "version": "1.0.0",
  "description": "Use when the question specifically asks for sample-level fusion abundance or FFPM at gene-pair, breakpoint, or isoform level.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/{entity_level}/{entity_id}",
  "timeout_seconds": 20,
  "max_output_bytes": 300000,
  "parameters": {"type": "object", "properties": {"entity_level": {"type": "string", "enum": ["gene_pair", "breakpoint", "isoform"]}, "entity_id": {"type": "string", "minLength": 1, "maxLength": 2000}}, "required": ["entity_level", "entity_id"], "additionalProperties": false},
  "examples": [{"question": "这个 isoform 在各细胞系中的 FFPM 是多少？", "arguments": {"entity_level": "isoform", "entity_id": "exact-isoform-id"}}],
  "evidence_boundaries": ["RECONSTRUCTED_FFPM equals support reads times one million divided by mapped reads.", "It is not gene expression TPM, FPKM, or absolute abundance."]
}
---
# Fusion abundance

Return only the selected entity's sample observations. Always name the entity level, show the `RECONSTRUCTED_FFPM` label, and state when the denominator is unavailable.
