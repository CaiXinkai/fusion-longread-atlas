---
{
  "name": "isoform-details",
  "version": "1.0.0",
  "description": "Retrieve one exact fusion isoform with splice-chain, sequence metadata, sample observations and reconstructed FFPM.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/isoforms/{isoform_id}",
  "timeout_seconds": 20,
  "max_output_bytes": 500000,
  "parameters": {"type": "object", "properties": {"isoform_id": {"type": "string", "minLength": 1, "maxLength": 2000}, "include_sequence": {"type": "boolean"}}, "required": ["isoform_id", "include_sequence"], "additionalProperties": false},
  "examples": [{"question": "查看该 isoform 的剪接链和样本丰度", "arguments": {"isoform_id": "exact-isoform-id", "include_sequence": false}}],
  "evidence_boundaries": ["Reference-guided sequence is not experimental full-length validation.", "FFPM is reconstructed, not TPM or FPKM."]
}
---
# Isoform details

Use an exact isoform ID. Request nucleotide sequence only when the user explicitly needs it. Keep splice-chain identity distinct from exact sequence equivalence.
