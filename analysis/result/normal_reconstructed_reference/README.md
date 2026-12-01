# Normal-sample reconstructed fusion RNA reference

This resource is derived from the independent normal-sample long-read
reconstruction run. Of 3,538 high-confidence sample-level fusion calls in 99
samples with relevant calls, 1,092 have read-supported reconstructed RNA
sequences and 2,446 have no validated sequence under the same reconstruction
rules. The 99 samples are the samples processed by this run, not a claim that
the broader normal cohort contains only 99 samples.

Files:

- `06_summary.json`: run counts and projection classes.
- `06_reference_projected_isoform_audit.tsv.gz`: all 3,538 calls, including
  failed reconstruction reasons. Do not interpret a failure as absence of a
  fusion RNA.
- `06_all_reference_projected_isoforms.fa.gz`: the 1,092 sample-level
  reconstructed sequences.
- `06_best_hc_isoform_reference_sequences.fa.gz`: 729 nonredundant
  representative sequences from the reconstruction run.

The website's `normal` tag is a **reconstructed-structure match**, not a
gene-pair-only match. It requires the same directed gene pair, exact projected
breakpoints on both partners, and the same internal genomic splice boundaries;
outer RNA termini are not part of the structure key. The matching code is
`analysis/pipeline/mature_isoform/11_build_normal_reconstructed_reference.py`,
and its site output is `docs/data/normal_structure_matches.json`. A missing
tag is not evidence of cancer specificity. Terminal-end annotations, if
present, are separate from this structural match and do not imply physical
cap/poly(A) or FLNC validation.
