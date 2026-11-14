---
{"name":"semantic-aggregate","version":"1.1.0","description":"General declarative read-only Atlas statistics: safely count, rank or compare gene pairs, breakpoints and isoforms using allowlisted dimensions, metrics and equality filters; never accepts model-written SQL or Cypher.","entrypoint":"scripts/query.py","api_method":"POST","api_path":"/api/v1/analytics/aggregate","timeout_seconds":60,"max_output_bytes":200000,"parameters":{"type":"object","properties":{"entity_level":{"type":"string","enum":["gene_pair","breakpoint","isoform"]},"group_by":{"type":"array","minItems":0,"maxItems":2,"uniqueItems":true,"items":{"type":"string","enum":["cancer","cell_line","project","platform","cohort","splice_type"]}},"metrics":{"type":"array","minItems":1,"maxItems":5,"uniqueItems":true,"items":{"type":"string","enum":["count_entities","count_samples","count_cell_lines","sum_supporting_reads","mean_reconstructed_ffpm"]}},"filters":{"type":"array","minItems":0,"maxItems":6,"items":{"type":"string","maxLength":200}},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["entity_level","group_by","metrics","filters","limit"],"additionalProperties":false},"examples":[{"question":"按癌种统计 gene pair 数量前 5 名","arguments":{"entity_level":"gene_pair","group_by":["cancer"],"metrics":["count_entities"],"filters":[],"limit":5}},{"question":"K562 细胞系中各剪接类型的 isoform 数量","arguments":{"entity_level":"isoform","group_by":["splice_type"],"metrics":["count_entities"],"filters":["cell_line=K562"],"limit":20}},{"question":"按项目比较 breakpoint 覆盖的样本数前 10 名","arguments":{"entity_level":"breakpoint","group_by":["project"],"metrics":["count_samples"],"filters":[],"limit":10}},{"question":"按平台列出 gene pair 的支持 reads 总数","arguments":{"entity_level":"gene_pair","group_by":["platform"],"metrics":["sum_supporting_reads"],"filters":[],"limit":20}}],"evidence_boundaries":["Report the returned query plan and denominator in ordinary language.","Aggregates describe represented database observations, not prevalence, enrichment or clinical effect.","Only allowlisted dimensions, metrics and equality filters are accepted; never pass SQL, Cypher or free-form query text."]}
---
# General Atlas statistics

Use this Skill for a structured question that can be expressed as a count, ranking,
grouped comparison, or equality-filtered summary of **gene pairs**, **breakpoints**
or **isoforms**. It is the general statistics route; do not create a new Skill for
each metric combination.

Choose exactly these controlled components:

- `entity_level`: the item being counted (`gene_pair`, `breakpoint`, or `isoform`).
- `group_by`: zero to two available dimensions. `splice_type` is only meaningful for
  isoforms.
- `metrics`: one or more returned measurements.
- `filters`: exact `key=value` constraints only, for example `cancer=LUAD` or
  `cell_line=K562`; never insert SQL/Cypher, wildcards, operators, or prose.
- `limit`: the requested top-N, otherwise a modest number such as 20.

Ask a clarification instead of guessing when “most common”, “highest”, “abundance”,
or “expression” has no stated denominator or measurement. Explain that the output
describes records represented in the current Atlas release rather than population
prevalence or clinical effect.

