# Fusion long-read core database

This directory defines and builds the normalized database core from the current
Step 00 sample metadata and the official Step 01 high-confidence results.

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
python "analysis/database/build_fusion_database.py" `
  "." `
  --force
```

The default output is `analysis/database/fusion_longread_core.sqlite` and the
default source is `analysis/result/01.recommended_ctat_ffpm0_plus_hc3`.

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
