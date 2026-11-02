---
{
  "name": "normal-evidence",
  "version": "1.0.0",
  "description": "Retrieve the controlled normal-background evidence state and matched normal features for one exact isoform.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/normal-evidence/{isoform_id}",
  "timeout_seconds": 20,
  "max_output_bytes": 300000,
  "parameters": {"type": "object", "properties": {"isoform_id": {"type": "string", "minLength": 1, "maxLength": 2000}}, "required": ["isoform_id"], "additionalProperties": false},
  "examples": [{"question": "这个 isoform 在正常长读长样本中检出了吗？", "arguments": {"isoform_id": "exact-isoform-id"}}],
  "evidence_boundaries": ["NOT_DETECTED_IN_TESTED_NORMAL_DATA is not proof of cancer specificity.", "UNTESTED is not a negative result."]
}
---
# Normal evidence

Use only an exact isoform ID. Report the returned controlled evidence state verbatim before interpretation. Never convert untested or not-detected states into cancer specificity.
