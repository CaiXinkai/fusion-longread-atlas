---
{
  "name": "breakpoint-details",
  "version": "1.0.0",
  "description": "Retrieve one exact breakpoint with coordinates, child isoforms and sample observations, including reconstructed FFPM.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/breakpoints/{breakpoint_id}",
  "timeout_seconds": 20,
  "max_output_bytes": 300000,
  "parameters": {"type": "object", "properties": {"breakpoint_id": {"type": "string", "minLength": 1, "maxLength": 1000}}, "required": ["breakpoint_id"], "additionalProperties": false},
  "examples": [{"question": "这个 breakpoint 有哪些 isoform？", "arguments": {"breakpoint_id": "exact-breakpoint-id-from-search"}}],
  "evidence_boundaries": ["Coordinates are standardized representative breakpoints.", "FFPM is reconstructed from support reads and mapped reads."]
}
---
# Breakpoint details

Only use an exact breakpoint ID returned by the atlas. Keep breakpoint-level evidence separate from gene-pair and isoform evidence.
