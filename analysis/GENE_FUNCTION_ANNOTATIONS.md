# Gene function labels

The atlas assigns labels to each fusion partner independently. Labels are multi-valued, source-versioned, and describe the referenced gene; they do not establish that a particular fusion is functional or clinically actionable.

| Atlas label | Source | Import rule |
|---|---|---|
| Kinase | KinHub/OpenKinome human kinase list | HGNC Name |
| Transcription factor | Lambert et al. Human Transcription Factors v1.01 | Official TF gene-name list |
| lncRNA | HGNC approved symbols | `Locus type = RNA, long non-coding` |
| Oncogene | OncoKB Cancer Gene List | `Gene Type` contains `ONCOGENE` |
| Tumor suppressor | OncoKB Cancer Gene List | `Gene Type` contains `TSG` |
| Epigenetic modifier | EpiFactors 2.1 | `Function` contains an enzymatic histone writer/eraser or DNA modification role; readers and cofactors are excluded |

Run `python analysis/pipeline/core/17_import_gene_function_annotations.py --refresh` to refresh the source cache and import annotations. Without `--refresh`, the checked source cache is reused for reproducible rebuilds.
