# Database build report

Generated: `2026-11-02T15:37:18.561807+00:00`

Database SHA-256: `e8a3f5954fde0266e86ea01bba1d730381f501fd3012325f2ed69777839a7444`

## Runs

- `step01_0951b30a28ef2aed` — schema `1.4.0`, created `2026-11-02T15:27:36.289803+00:00`

## Row counts

| Table | Rows |
|---|---:|
| `sample` | 167 |
| `gene_pair` | 14,052 |
| `breakpoint` | 20,241 |
| `isoform` | 21,708 |
| `gene_pair_sample_call` | 16,612 |
| `breakpoint_sample_call` | 24,192 |
| `isoform_sample_call` | 25,405 |
| `sequence_object` | 21,487 |
| `isoform_sequence` | 21,708 |
| `isoform_normal_annotation` | 21,708 |
| `isoform_normal_match_evidence` | 205 |
| `excluded_call` | 13,992 |
| `annotation_source` | 0 |
| `entity_annotation` | 0 |

## Quality gates

| Check | Result |
|---|---|
| `integrity_ok` | `True` |
| `foreign_key_violations` | `0` |
| `orphan_breakpoints` | `0` |
| `orphan_isoforms` | `0` |
| `samples_without_run_status` | `0` |
| `isoforms_without_sequence` | `0` |
| `provenance_schema_present` | `True` |
| `samples_without_workflow_execution` | `0` |
| `workflow_executions_without_sample` | `0` |
| `normalized_data_assets` | `0` |

## Evidence semantics

Catalog version: `1.1.0`

Catalog SHA-256: `fcd8fa648a5f50d60e56eb246e99bdf0a9ab7cbe0d9a60a4fea5a36f2d6e8d91`

Registered evidence components: `8`

## Semantic quality gates

| Check | Result |
|---|---|
| `missing_tables` | `[]` |
| `missing_views` | `[]` |
| `missing_indexes` | `[]` |
| `sensitive_columns_in_public_views` | `{}` |
| `schema_version_supported` | `True` |
| `isoforms_without_normal_state` | `0` |
| `invalid_sample_cohorts` | `0` |
| `cancer_samples_without_cell_line` | `0` |
| `cancer_samples_without_cancer_label` | `0` |
| `invalid_mapping_rates` | `0` |
| `invalid_gene_pair_support_reads` | `0` |
| `invalid_breakpoint_support_reads` | `0` |
| `invalid_isoform_support_reads` | `0` |
| `isoform_parent_gene_pair_mismatches` | `0` |
| `breakpoint_identity_mismatches` | `0` |
| `isoform_identity_mismatches` | `0` |
| `unknown_splice_types` | `0` |
| `unknown_normal_evidence_states` | `0` |
| `invalid_evidence_tiers` | `0` |
| `orphan_entity_annotations` | `0` |

## Reconstructed FFPM coverage

| Entity level | Observations | Reconstructable | Coverage |
|---|---:|---:|---:|
| `gene_pair` | 16,612 | 16,612 | 100.00% |
| `breakpoint` | 24,192 | 24,192 | 100.00% |
| `isoform` | 25,405 | 25,405 | 100.00% |

## External annotations and evidence graph

- Annotation sources: `0`
- Annotation records: `0`
- Domain prediction status: `NOT_IMPORTED`
- Graph nodes: `65,817`
- Graph edges: `100,022`

Overall result: **PASS**
