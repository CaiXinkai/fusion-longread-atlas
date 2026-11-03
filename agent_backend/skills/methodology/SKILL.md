---
{
  "name": "methodology",
  "version": "1.0.0",
  "description": "Explain atlas scope and evidence limits for overview, normal evidence, sequence reconstruction, detection confidence, or reconstructed FFPM.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/methodology/{topic}",
  "timeout_seconds": 10,
  "max_output_bytes": 50000,
  "parameters": {"type": "object", "properties": {"topic": {"type": "string", "enum": ["overview", "normal", "sequence", "confidence", "ffpm"]}}, "required": ["topic"], "additionalProperties": false},
  "examples": [{"question": "高置信融合代表致癌吗？", "arguments": {"topic": "confidence"}}, {"question": "RECONSTRUCTED_FFPM 如何计算？", "arguments": {"topic": "ffpm"}}],
  "evidence_boundaries": ["Methodology text describes interpretation limits and does not provide clinical advice."]
}
---
# Methodology

Use the closest controlled topic. Do not extend the returned scope into clinical diagnosis, treatment, pathogenicity or actionability.
