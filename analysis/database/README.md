# Fusion long-read core database

The pre-functional-annotation evidence foundation is documented in
[`EVIDENCE_FOUNDATION.md`](EVIDENCE_FOUNDATION.md). Machine-readable evidence
semantics are versioned in `evidence_catalog.json`; database builds and Agent
deployments must preserve its calculation, missing-value and interpretation
boundaries.

Schema 1.3 transparent component summaries and observational tiers are defined
in [`STAGE2_EVIDENCE_PROFILES.md`](STAGE2_EVIDENCE_PROFILES.md).

Schema 1.4 provenance-rich external annotations and the lightweight evidence
graph are defined in [`STAGE4_EVIDENCE_GRAPH.md`](STAGE4_EVIDENCE_GRAPH.md).
Until real domain predictions are imported, coverage remains explicitly
`NOT_IMPORTED`.

This directory defines and builds the normalized database core from the
167-sample cancer-only metadata and its official Step 01 high-confidence results.

## Entity hierarchy

```text
sample
  |-- gene_pair_sample_call  -> gene_pair
  |-- breakpoint_sample_call -> breakpoint -> gene_pair
  `-- isoform_sample_call    -> isoform -> breakpoint -> gene_pair

pipeline_run -> run_metric
             -> sample_run_status
             -> hotspot_gene
             -> excluded_call
```

Entity tables store each standardized feature once. Sample-call tables store
the evidence observed in each sample and are versioned by `run_id`. This avoids
duplicating structural annotations while preserving the exact filtering run.

## Build

```powershell
python "analysis/pipeline/core/09_build_fusion_database.py" `
  "." `
  --force
```

The default output is `analysis/database/fusion_longread_core.sqlite`. The
default inputs are:

- `analysis/result/00.cancer_samples/00_cancer_sample_metadata.tsv`
- `analysis/result/01.cancer167_recommended_ctat_ffpm0_plus_hc3`

The database contains the 167 cancer samples only. Singh 2020 GTEx matches are
external annotations and are not inserted as locally detected Normal samples.

The rebuild command also imports the final v4 global sequence collection from
`analysis/result/global_fusion_isoform_sequences_v4`.
`sequence_object` stores each distinct sequence once, while `isoform_sequence`
maps all 21,708 global HC isoforms to those objects and retains the normalized
RNA-junction direction, breakpoint offset and equivalence audit fields. Exact
sequence identity never merges the biological isoform entities. The public
exporter creates on-demand detail data plus dedicated sequence-tool shards for
the browser-local similarity search and junction-primer designer.

Global reconstructed sequences are deliberately not assigned to a single
representative sample. Per-sample observations and read support remain in
`isoform_sample_call`; the sequence layer describes the global isoform entity.

## Important semantics

- `gene_pair_id` is direction preserving: `left_gene|right_gene`.
- `breakpoint_id` includes the standardized representative coordinates.
- `isoform_id` includes breakpoint, splice type and standardized internal chain.
- A missing sample call is not automatically a biological negative. Consult
  `sample_run_status`; `pending_no_calls` means that upstream calls are absent.
- Dynamic hotspot calls and all run parameters are attached to `run_id`.
- Step 03 classifications, BAM-level alignment evidence, known-fusion databases,
  ORF/domain annotations and neoantigens are extension layers, not part of v1 core.

## Primary query views

- `v_gene_pair_burden_by_sample`
- `v_breakpoint_burden_by_sample`
- `v_isoform_burden_by_sample`
- `v_isoform_observation`
- `v_gene_pair_cohort_summary`

Example:

```sql
SELECT gene_pair_id, cancer_sample_count, normal_sample_count
FROM v_gene_pair_cohort_summary
WHERE cancer_sample_count > 0
ORDER BY cancer_sample_count DESC;
```

## Agent database baseline

The Agent-facing field contract, sensitive-field exclusions, API resource map,
SQLite read-only rules and future PostgreSQL role policy are defined in
`AGENT_DATA_CONTRACT.md`.

Audit a rebuilt database before starting an Agent data service:

```powershell
python analysis/database/audit_agent_database.py `
  analysis/database/fusion_longread_core.sqlite `
  --fail-on-error
```

The audit opens SQLite with `mode=ro&immutable=1`, verifies the required schema,
views and indexes, checks entity integrity and fails if a public query view
exposes a known path-bearing field.
