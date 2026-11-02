---
{"name":"compare-cell-lines","version":"1.0.0","description":"Compare 2 to 5 cancer cell lines by represented samples, fusion entity counts, support and pairwise gene-pair overlap.","entrypoint":"scripts/query.py","api_method":"POST","api_path":"/api/v1/research/cell-lines/compare","timeout_seconds":70,"max_output_bytes":120000,"parameters":{"type":"object","properties":{"cell_lines":{"type":"array","items":{"type":"string","minLength":2,"maxLength":40},"minItems":2,"maxItems":5,"uniqueItems":true}},"required":["cell_lines"],"additionalProperties":false},"examples":[{"question":"比较 MCF7 和 K562 的融合图谱","arguments":{"cell_lines":["MCF7","K562"]}},{"question":"Compare fusion observations in MCF7 and K562","arguments":{"cell_lines":["MCF7","K562"]}}],"evidence_boundaries":["Compare represented cancer samples only.","Do not treat unique observations as cell-line specificity without statistical testing and matched experimental design.","Do not infer mechanism or clinical significance."]}
---
# Compare cell lines

Report entity counts and overlaps with sample representation. Do not convert a
database-only difference into a biological specificity claim.
