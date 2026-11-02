---
{
  "name": "compare-isoforms",
  "version": "1.0.0",
  "description": "Compare 1 to 10 exact fusion isoform IDs across breakpoint, splice-chain, normal evidence, sequence length and cancer observations.",
  "entrypoint": "scripts/query.py",
  "api_method": "POST",
  "api_path": "/api/v1/isoforms/compare",
  "timeout_seconds": 20,
  "max_output_bytes": 300000,
  "parameters": {"type": "object", "properties": {"isoform_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 2000}, "minItems": 1, "maxItems": 10, "uniqueItems": true}}, "required": ["isoform_ids"], "additionalProperties": false},
  "examples": [{"question": "比较这两个 isoform", "arguments": {"isoform_ids": ["isoform-id-1", "isoform-id-2"]}}],
  "evidence_boundaries": ["Only exact IDs are compared.", "Missing IDs are omitted and must be reported."]
}
---
# Compare isoforms

Use exact IDs obtained from the atlas. Compare only returned fields, and explicitly identify requested IDs that were not returned.
