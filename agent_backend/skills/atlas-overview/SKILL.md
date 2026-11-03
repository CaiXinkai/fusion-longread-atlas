---
{
  "name": "atlas-overview",
  "version": "1.0.0",
  "description": "Use for database size, release version, coverage, entity counts, cancer types, cell lines, and normal-evidence state totals.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/metadata",
  "timeout_seconds": 75,
  "max_output_bytes": 100000,
  "parameters": {"type": "object", "properties": {}, "additionalProperties": false},
  "examples": [{"question": "数据库中有多少个 gene pair 和 isoform？", "arguments": {}}],
  "evidence_boundaries": ["Counts describe only the current database release."]
}
---
# Atlas overview

Run this Skill for release-level counts and coverage. Report the returned run ID and schema version. Do not infer biological prevalence from database row counts.
