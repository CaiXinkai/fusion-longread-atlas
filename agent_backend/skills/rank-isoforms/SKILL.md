---
{
  "name": "rank-isoforms",
  "version": "1.0.0",
  "description": "Use when the question asks which isoforms occur in the most cancer cell lines, requests a top isoform ranking by distinct cell-line observations, or asks for the most widely observed isoform across cancer cell lines.",
  "entrypoint": "scripts/query.py",
  "api_method": "GET",
  "api_path": "/api/v1/rankings/isoforms",
  "timeout_seconds": 70,
  "max_output_bytes": 200000,
  "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 25}}, "required": ["limit"], "additionalProperties": false},
  "examples": [
    {"question": "数据库中在最多细胞系中出现的 isoform 是哪一个？", "arguments": {"limit": 10}},
    {"question": "Which isoform occurs in the most cancer cell lines?", "arguments": {"limit": 10}}
  ],
  "evidence_boundaries": ["The ranking counts distinct non-empty cell_line values among Cancer-cohort sample observations.", "This observational ranking is not expression, population prevalence, pathogenicity, or clinical significance."]
}
---
# Rank isoforms by observed cancer cell lines

Report the first row as the top isoform and state its distinct cancer-cell-line count. Explain that ties are resolved by cancer sample count, supporting reads, and isoform identifier. Do not describe the ranking as expression, prevalence, pathogenicity, or clinical importance.
