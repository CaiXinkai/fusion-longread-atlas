# V4 mature fusion-RNA resource

> Historical 21,708-global-HC workflow: its builder/importer are archived under `analysis/pipeline/archive/unused_global_hc_21708/`. The current 16,158-sequence workflow is documented in [CURRENT_RESOURCE.zh.md](CURRENT_RESOURCE.zh.md).

This resource updates the database sequence layer without changing the
underlying high-confidence (HC) cancer call catalogue.

## Database-facing labels

Every global HC isoform remains in the database.  The public detail page shows
only the following two mature-RNA labels:

| Label | Definition |
|---|---|
| Read-supported RNA sequence: available | At least one sample-level HC call passed V4 raw-read/GRCh38 genomic exon-chain reconstruction.  The database stores the best representative projection across samples. |
| Read-supported RNA sequence: unavailable | The HC call is retained, but no sample-level call yielded a V4-passing representative sequence.  This is a sequence limitation, not evidence that the fusion is absent. |
| Annotation-supported full-length candidate: Yes | At least one clean, fusion-junction-spanning read reaches both parental GENCODE v44 transcript termini within 50 bp and has CDS-span evidence consistent with the same parental transcript on each side. |
| Annotation-supported full-length candidate: No | The isoform has no sample-level read satisfying the preceding strict operational criterion.  It can still have a valid observed-span RNA sequence and an ORF prediction. |

The full-length label is an annotation-terminal operational definition.  It is
not direct evidence of a 5′ cap, a poly(A) tail, PacBio FLNC status, protein
expression, or protein function.

## Scope

All V4 sequence-available isoforms are eligible for ORF/domain prediction.
`annotation_supported_full_length` is never used to filter the ORF input.

## Build and import

On the analysis server, create a compact transferable bundle from the completed
V4 run and final 50-bp terminal audit.  On the local database workspace, import
that bundle with `18_import_v4_mature_isoform_resource.py`, audit the database,
and re-export the public JSON snapshot.
