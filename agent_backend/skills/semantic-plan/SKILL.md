---
{"name":"semantic-plan","version":"1.1.0","description":"Execute a typed, audited Atlas query plan using only catalog-defined metrics, filters and dimensions; never accepts SQL or Cypher.","entrypoint":"scripts/query.py","api_method":"POST","api_path":"/api/v1/semantic-plan","timeout_seconds":45,"max_output_bytes":300000,"parameters":{"type":"object","properties":{"plan_json":{"type":"string","minLength":20,"maxLength":12000,"description":"JSON plan. Catalog: source=atlas; operation=aggregate; entity_level=gene_pair|breakpoint|isoform; metrics=distinct_entities|supporting_sample_count|supporting_cell_line_count|cross_sample_reproducibility|total_supporting_reads|mean_reconstructed_ffpm; dimensions for all entities=cancer|cell_line|project|platform|cohort, plus splice_type for isoform only. A metric must be valid for the entity and every filter/group dimension. cross_sample_reproducibility is a repeat-observation count, not population prevalence."}},"required":["plan_json"],"additionalProperties":false},"examples":[{"question":"按癌种列出支持样本数最多的 gene pair 前 10 名","arguments":{"plan_json":"{\"data_release\":\"current\",\"steps\":[{\"id\":\"rank_by_cancer\",\"source\":\"atlas\",\"operation\":\"aggregate\",\"entity_level\":\"gene_pair\",\"group_by\":[\"cancer\"],\"metrics\":[\"supporting_sample_count\"],\"filters\":{\"cohort\":\"Cancer\"},\"limit\":10}]}"}}],"evidence_boundaries":["The data API validates every entity, metric, dimension and filter against a versioned semantic catalog before execution.","cross_sample_reproducibility is a count-based repeat-observation signal, not a biological reproducibility or population-prevalence estimate.","The execution audit records the normalized plan, concrete data release, result summary and duration without raw user question text."]}
---
# Validated semantic plan

Use this Skill for Atlas count, grouping, ranking and filtering questions that
are not covered by a simpler reviewed Skill.  Construct JSON only from the
semantic catalog.  Never place SQL, Cypher, shell text, paths or free-form
column names in `plan_json`.

If the requested statistic lacks a metric, denominator or cohort definition,
ask one concise clarification covering every missing required field.
