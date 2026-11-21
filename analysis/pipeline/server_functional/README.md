# Fusion isoform ORF/domain server workflow

This directory is uploaded to `/data4/cxk/longread_data/server_functional/`.
It expects the structural-QC directory at
`/data4/cxk/longread_data/12.inputs_qc/`.

## Recommended lite database setup

The first-pass workflow does not require the large InterProScan bundle. Download
reviewed human Swiss-Prot plus Pfam-A with:

```bash
cd /data4/cxk/longread_data
conda activate fusion-functional
bash server_functional/download_lite_databases.sh
```

The script downloads into `/data4/cxk/longread_data/databases_lite/`, verifies
the Pfam checksum, decompresses both resources and runs `hmmpress`. Pfam-A is
about 399 MB compressed; extra space is required for the decompressed HMM and
its indexes.

## Full-mode optional resource

- TransDecoder, DIAMOND and HMMER (the supplied Conda environment installs them)
- a local InterProScan installation, only when full integrated annotation is
  required

InterProScan is intentionally not placed in the Conda environment because its
official distribution includes its own large data bundle. Lite mode is the
default (`RUN_INTERPROSCAN=0`). The Swiss-Prot and Pfam paths already point to
the output of `download_lite_databases.sh`.

```bash
SWISSPROT_FASTA="${BASE}/databases_lite/uniprot/uniprot_sprot_human.fasta"
PFAM_HMM="${BASE}/databases_lite/Pfam/Pfam-A.hmm"
INTERPROSCAN="/data4/software/interproscan/interproscan.sh"
```

## Installation and execution

```bash
cd /data4/cxk/longread_data
conda env create -f server_functional/environment.yml
mkdir -p logs
sbatch server_functional/run_fusion_orf_domain.slurm
```

To enable an existing local InterProScan installation:

```bash
sbatch --export=ALL,RUN_INTERPROSCAN=1 server_functional/run_fusion_orf_domain.slurm
```

For a non-SLURM server, remove/comment the `#SBATCH` lines and run:

```bash
bash server_functional/run_fusion_orf_domain.slurm
```

The runner is restartable. If TransDecoder LongOrfs has already produced a
non-empty `longest_orfs.pep`, it is reused instead of repeating ORF enumeration.

## Main outputs

- `13.orf_domain/final/fusion_orf_annotation.tsv.gz`
- `13.orf_domain/transdecoder/transdecoder_isoform_id_map.tsv.gz`
- `13.orf_domain/final/fusion_junction_orfs.pep.fa`
- `13.orf_domain/final/fusion_junction_orfs.cds.fa`
- `13.orf_domain/domains/fusion_junction_orfs.interproscan.tsv`
- `13.orf_domain/domains/fusion_junction_orfs.interproscan.gff3`
- `13.orf_domain/domains/fusion_junction_orfs.interproscan.json`
- `13.orf_domain/final/run_metadata.tsv`

## Export results for the Atlas database

After a completed run, create a provenance-ready TSV for the local SQLite
database.  The export contains one `orf_prediction` record for each selected
TransDecoder ORF, junction/NMD/Swiss-Prot fields, and Pfam hits restricted to
the final selected ORFs.  It does **not** infer whether a parental domain was
retained or disrupted.

```bash
python server_functional/export_functional_annotations.py \
  --orf-annotation 13.orf_domain/final/fusion_orf_annotation.tsv.gz \
  --pfam-domtblout 13.orf_domain/domains/longest_orfs.pfam.domtblout \
  --output 13.orf_domain/final/fusion_functional_annotations.tsv
```

For strict parental-CDS in-frame/frameshift calls, use the same GENCODE v44
annotation release used for reference-guided sequence reconstruction.  This is
separate from the predicted-ORF `junction_phase`, which must not be interpreted
as a parental frame-conservation call.

```bash
python server_functional/classify_fusion_frame.py \
  --orf-annotation 13.orf_domain/final/fusion_orf_annotation.tsv.gz \
  --manifest 12.inputs_qc/12_fusion_isoform_functional_manifest.tsv.gz \
  --blocks 12.inputs_qc/12_fusion_isoform_exon_blocks.tsv.gz \
  --gtf /path/to/gencode.v44.annotation.gtf.gz \
  --output 13.orf_domain/final/fusion_orf_parental_cds_frame.tsv

python server_functional/export_functional_annotations.py \
  --orf-annotation 13.orf_domain/final/fusion_orf_annotation.tsv.gz \
  --pfam-domtblout 13.orf_domain/domains/longest_orfs.pfam.domtblout \
  --frame-classification 13.orf_domain/final/fusion_orf_parental_cds_frame.tsv \
  --output 13.orf_domain/final/fusion_functional_annotations.tsv
```

Copy the resulting TSV to the local project and import it with the core
annotation importer:

```powershell
python analysis/pipeline/core/16_import_external_annotations.py `
  --database analysis/database/fusion_longread_core.sqlite `
  --input analysis/result/functional_annotation/13.orf_domain/fusion_functional_annotations.tsv `
  --source-id transdecoder_pfam_fusion_orfs_2026_11_19 `
  --source-name "TransDecoder plus Pfam fusion-isoform predictions" `
  --source-version "2026-11-19 server run; exact software and Pfam versions in run_metadata.tsv" `
  --citation "TransDecoder ORF prediction; HMMER Pfam-A domain scan" `
  --retrieved-at "2026-11-19T07:44:48Z"
```

The importer replaces the previous snapshot for the same `source-id`
transactionally.  Run `analysis/database/audit_agent_database.py` after the
import and regenerate the site JSON only after the public exporter has been
extended to display the selected annotation fields.

`junction_phase` means the number of coding nucleotides contributed by the 5'
partner modulo three. It describes where the fusion junction falls relative to
the predicted ORF; it is not by itself proof that the parental CDSs are in
frame. The NMD result applies the 55-nt rule to projected exon blocks and is
therefore reported as likely/unlikely/uncertain.

The input biological isoform identifiers contain GFF3-reserved punctuation.
The workflow therefore uses compact temporary identifiers such as
`FISO00000001`; `transdecoder_isoform_id_map.tsv.gz` preserves the exact mapping,
and `fusion_orf_annotation.tsv.gz` reports the original `isoform_id`.

## Reference-completed fusion-protein hypotheses

`build_reference_completed_fusion_hypotheses.py` is intentionally a separate
fourth evidence layer.  It retains the long-read-defined isoform as the only
biological entity and uses a reference only for unobserved terminal sequence.
It accepts a transcript model only when **every** observed block on that side
matches the same protein-coding transcript's exon chain in order.  It does not
enumerate every transcript compatible with a breakpoint alone.

The output distinguishes `LONG_READ_SUPPORTED_STRUCTURE`, local
observed-fragment ORFs, parental-CDS frame inference, and
`REFERENCE_COMPLETED_FUSION_PROTEIN_CANDIDATE`.  A candidate records its two
transcript models, imputed 5'/3' nucleotide counts, observed fraction and
transcript-dependence.  No candidate is evidence that a full protein was
expressed.

```bash
python server_functional/build_reference_completed_fusion_hypotheses.py \
  --manifest 12.inputs_qc/12_fusion_isoform_functional_manifest.tsv.gz \
  --blocks 12.inputs_qc/12_fusion_isoform_exon_blocks.tsv.gz \
  --gtf /path/to/gencode.v44.annotation.gtf.gz \
  --reference-fasta /path/to/GRCh38.primary_assembly.genome.fa \
  --output 13.orf_domain/final/reference_completed_fusion_hypotheses.tsv \
  --proteins 13.orf_domain/final/reference_completed_fusion_hypotheses.pep.fa
```
