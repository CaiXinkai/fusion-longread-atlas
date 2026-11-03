# Ordered production pipeline

Keyword-based literature discovery, licensed full-text acquisition, PDF/XML
parsing, knowledge extraction and provenance tracking are maintained separately
in `literature_knowledge/`. Its reviewed output can enter the core database via
Step 16 without conflating literature reports with sample observations.

The maintained production scripts are in `core/` and are numbered in execution
order. Historical, experimental and superseded implementations are retained in
`archive/`; they are not part of the current database build.

## Core order

1. `00_run_ctat_lr_fusion.sh` — run CTAT-LR-Fusion from aligned BAM files.
   It calls `00a_build_ctat_nr_isoforms.py` and
   `00b_qc_ctat_nr_isoforms.py` for retained upstream outputs.
2. `01_add_alignment_qc_to_metadata.py` — add alignment reports to canonical
   sample metadata.
3. `02_select_cancer_samples.py` — select the authoritative cancer inventory.
4. `03_build_standardized_fusion_keys.py` — filter calls, build standardized
   keys, and emit global HC isoform entities.
5. `04_filter_cancer_only_calls.py` — materialize cancer-only call tables.
6. `05_annotate_external_normal.py` — attach external GTEx normal annotations.
7. `06_summarize_pan_cancer.py` — create pan-cancer summaries.
8. `07_build_genome_chain_fusion_sequences.py` — reconstruct one reference
   sequence per global HC isoform entity.
9. `08_build_sequence_equivalence_catalog.py` — identify exact sequence
   equivalence without merging isoform entities.
10. `09_build_fusion_database.py` with `09_schema.sql` — build SQLite.
11. `10_import_isoform_sequences.py` — import v4 sequence objects and mappings.
12. `11_export_public_site_data.py` — publish website data shards.
13. `12_prepare_functional_inputs.py` — join the database, step-07 exon-chain
    audit and external GTEx normal tags; perform structural QC; and export the
    manifest, transcript-coordinate exon blocks and QC-pass FASTA used by the
    ORF/domain extension workflow.
14. `13_prepare_normal_sample_metadata.py` — build the normal-only 109-sample
    manifest used for independent clustering.
15. `14_tag_cancer_isoforms_with_normal.py` — match independently clustered
    normal isoforms back to cancer isoforms at directed gene-pair, breakpoint
    and internal-chain levels. `normal_detected=TRUE` requires all three levels
    plus the same splice type.
16. `15_import_normal_isoform_tags.py` — transactionally import the complete
    normal-evidence vocabulary and match audit into the canonical database.

Convenience runners:

- `run_02_to_06_cancer167.ps1`
- `run_09_to_11_database.ps1`
- `run_12_functional_inputs.ps1`
- `run_13_14_normal_clustering_and_tagging.ps1`

`run_09_to_11_database.ps1` is the canonical database release runner. It
rebuilds the core, imports sequences, reimports the existing normal-evidence
outputs, applies quality gates, and then refreshes the public export. It refuses
to publish when normal-evidence outputs are missing.

## Long-read normal clustering and cancer tagging

Run the normal samples through the same step-03 filtering and
representative-constrained clustering settings as the current cancer167 build,
then annotate (but do not expand) the cancer isoform catalogue:

```powershell
& "analysis/pipeline/core/run_13_14_normal_clustering_and_tagging.ps1"
```

The default breakpoint/internal-chain coordinate tolerance is 5 bp. Outputs
are written to
`analysis/result/04.normal_longread_annotation/`. The
match-evidence table is retained separately so every positive normal tag is
auditable down to the normal cluster and sample IDs.

## Functional annotation input and structural QC

Run after the database and final v4 sequence layer have been built:

```powershell
& "analysis/pipeline/core/run_12_functional_inputs.ps1"
```

The default hard filters require a sequence of at least 60 nt, at least 30 nt
on each side of the fusion junction, a valid step-07 projection, consistent
sequence/block lengths, a single left-to-right partner transition and a valid
junction offset. These thresholds can be changed explicitly:

```powershell
& "analysis/pipeline/core/run_12_functional_inputs.ps1" `
  -MinSequenceNt 60 `
  -MinArmNt 30 `
  -MaxNFraction 0
```

Outputs are written to
`analysis/result/functional_annotation/12.inputs_qc/`.
The exported sequences are labelled `REFERENCE_GUIDED_EXON_CHAIN`; structural
QC does not assert that their unobserved transcript ends are full length.

All paths are resolved from the repository root.
