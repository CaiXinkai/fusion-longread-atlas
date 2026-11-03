---
{"name":"annotation-coverage","version":"1.0.0","description":"Report imported external-annotation sources, record coverage and domain-prediction import status without treating missing imports as biological negatives.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/annotations/coverage","timeout_seconds":30,"max_output_bytes":100000,"parameters":{"type":"object","properties":{},"required":[],"additionalProperties":false},"examples":[{"question":"外部注释和 domain 预测导入了吗？","arguments":{}},{"question":"What external annotation sources are available?","arguments":{}}],"evidence_boundaries":["Coverage counts only imported versioned records.","Zero coverage does not mean biological absence.","Do not infer domain effects until actual prediction records are imported."]}
---
# External annotation coverage

Report source provenance and coverage exactly. An empty annotation layer is a
known not-imported state, not a negative annotation result.
