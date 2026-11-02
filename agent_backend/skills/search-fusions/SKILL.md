---
{
  "name": "search-fusions",
  "version": "1.0.0",
  "description": "Search direction-preserving fusion gene pairs by name or partner, optionally filtering cancer type, minimum cancer cell lines, or normal-evidence status.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/fusions",
  "timeout_seconds": 75,
  "max_output_bytes": 200000,
  "parameters": {"type": "object", "properties": {"query": {"type": "string", "maxLength": 120}, "cancer": {"type": "string", "maxLength": 120}, "min_cell_lines": {"type": "integer", "minimum": 0}, "normal_status": {"type": ["string", "null"], "enum": ["DETECTED_EXACT_ISOFORM", "RELATED_EVIDENCE_ONLY", "NOT_DETECTED_IN_TESTED_NORMAL_DATA", "UNTESTED", null]}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "offset": {"type": "integer", "minimum": 0, "maximum": 100000}}, "required": ["query", "cancer", "min_cell_lines", "normal_status", "limit", "offset"], "additionalProperties": false},
  "examples": [{"question": "查找包含 ALK 的肺癌融合", "arguments": {"query": "ALK", "cancer": "LUAD", "min_cell_lines": 0, "normal_status": null, "limit": 10, "offset": 0}}],
  "evidence_boundaries": ["Gene-pair direction is preserved.", "Absence from tested normal data does not prove cancer specificity."]
}
---
# Search fusions

Use filters only when the user states them. Preserve the returned gene-pair direction and pagination. Do not describe normal absence as a biological negative.
