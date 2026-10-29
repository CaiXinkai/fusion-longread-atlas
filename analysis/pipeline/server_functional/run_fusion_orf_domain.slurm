#!/usr/bin/env bash
#SBATCH --job-name=fusion_orf_domain
#SBATCH --cpus-per-task=32
#SBATCH --mem=128G
#SBATCH --time=3-00:00:00
#SBATCH --output=/data4/cxk/longread_data/logs/fusion_orf_domain.%j.out
#SBATCH --error=/data4/cxk/longread_data/logs/fusion_orf_domain.%j.err

set -euo pipefail

# ------------------------ user configuration ------------------------
BASE="/data4/cxk/longread_data"
INPUT_DIR="${BASE}/12.inputs_qc"
SCRIPT_DIR="${BASE}/server_functional"
OUTPUT_DIR="${BASE}/13.orf_domain"
THREADS="${SLURM_CPUS_PER_TASK:-32}"

# Existing local databases. Change these paths to match the server.
SWISSPROT_FASTA="${BASE}/databases_lite/uniprot/uniprot_sprot_human.fasta"
PFAM_HMM="${BASE}/databases_lite/Pfam/Pfam-A.hmm"

# InterProScan installation. The executable should be runnable directly.
INTERPROSCAN="/data4/software/interproscan/interproscan.sh"
RUN_INTERPROSCAN="${RUN_INTERPROSCAN:-0}"

# Optional environment activation. Edit or comment these lines if modules or
# containers are used instead.
if command -v conda >/dev/null 2>&1; then
    source "$(conda info --base)/etc/profile.d/conda.sh"
    conda activate fusion-functional
fi
# -------------------------------------------------------------------

mkdir -p "${BASE}/logs" "${OUTPUT_DIR}" "${OUTPUT_DIR}/transdecoder" \
    "${OUTPUT_DIR}/homology" "${OUTPUT_DIR}/domains" "${OUTPUT_DIR}/final"

MANIFEST="${INPUT_DIR}/12_fusion_isoform_functional_manifest.tsv.gz"
BLOCKS="${INPUT_DIR}/12_fusion_isoform_exon_blocks.tsv.gz"
INPUT_FASTA_GZ="${INPUT_DIR}/12_fusion_isoforms.structural_pass.fa.gz"
TRANSCRIPTS="${OUTPUT_DIR}/transdecoder/fusion_isoforms.structural_pass.fa"
ID_MAP="${OUTPUT_DIR}/transdecoder/transdecoder_isoform_id_map.tsv.gz"
# TransDecoder writes basename-derived products in the process working
# directory, not necessarily beside an absolute -t input path.
TD_BASENAME="$(basename "${TRANSCRIPTS}")"
TD_DIR="${BASE}/${TD_BASENAME}.transdecoder_dir"
LONG_PEP="${TD_DIR}/longest_orfs.pep"
TD_PEP="${BASE}/${TD_BASENAME}.transdecoder.pep"
TD_CDS="${BASE}/${TD_BASENAME}.transdecoder.cds"
TD_GFF="${BASE}/${TD_BASENAME}.transdecoder.gff3"

for required in "${MANIFEST}" "${BLOCKS}" "${INPUT_FASTA_GZ}" \
                "${SWISSPROT_FASTA}" "${PFAM_HMM}"; do
    if [[ ! -s "${required}" ]]; then
        echo "ERROR: required input is missing or empty: ${required}" >&2
        exit 2
    fi
done

for command_name in python TransDecoder.LongOrfs TransDecoder.Predict diamond hmmscan hmmpress; do
    if ! command -v "${command_name}" >/dev/null 2>&1; then
        echo "ERROR: command not found: ${command_name}" >&2
        exit 2
    fi
done

echo "[$(date)] Step 1/8: normalize FASTA identifiers"
python "${SCRIPT_DIR}/prepare_transdecoder_input.py" \
    --input "${INPUT_FASTA_GZ}" \
    --output "${TRANSCRIPTS}" \
    --id-map "${ID_MAP}"

echo "[$(date)] Step 2/8: enumerate long ORFs"
if [[ -s "${LONG_PEP}" ]]; then
    echo "Reusing completed LongOrfs result: ${LONG_PEP}"
else
    TransDecoder.LongOrfs -t "${TRANSCRIPTS}" -m 50
fi

echo "[$(date)] Step 3/8: build/search Swiss-Prot with DIAMOND"
SWISSPROT_DMND="${SWISSPROT_FASTA%.*}.dmnd"
if [[ ! -s "${SWISSPROT_DMND}" ]]; then
    diamond makedb --in "${SWISSPROT_FASTA}" --db "${SWISSPROT_DMND}"
fi
diamond blastp \
    --query "${LONG_PEP}" \
    --db "${SWISSPROT_DMND}" \
    --out "${OUTPUT_DIR}/homology/longest_orfs.swissprot.tsv" \
    --outfmt 6 qseqid sseqid pident length mismatch gapopen qstart qend sstart send evalue bitscore \
    --evalue 1e-5 --max-target-seqs 5 --threads "${THREADS}" --sensitive

echo "[$(date)] Step 4/8: scan candidate ORFs against Pfam"
if [[ ! -s "${PFAM_HMM}.h3f" ]]; then
    hmmpress "${PFAM_HMM}"
fi
hmmscan --cpu "${THREADS}" --cut_ga \
    --domtblout "${OUTPUT_DIR}/domains/longest_orfs.pfam.domtblout" \
    "${PFAM_HMM}" "${LONG_PEP}" \
    > "${OUTPUT_DIR}/domains/longest_orfs.pfam.txt"

echo "[$(date)] Step 5/8: select one evidence-supported ORF per isoform"
TransDecoder.Predict \
    -t "${TRANSCRIPTS}" \
    --retain_blastp_hits "${OUTPUT_DIR}/homology/longest_orfs.swissprot.tsv" \
    --retain_pfam_hits "${OUTPUT_DIR}/domains/longest_orfs.pfam.domtblout" \
    --single_best_only

echo "[$(date)] Step 6/8: annotate junction crossing, phase and NMD"
python "${SCRIPT_DIR}/annotate_fusion_orfs.py" \
    --manifest "${MANIFEST}" \
    --blocks "${BLOCKS}" \
    --id-map "${ID_MAP}" \
    --gff3 "${TD_GFF}" \
    --peptides "${TD_PEP}" \
    --blastp "${OUTPUT_DIR}/homology/longest_orfs.swissprot.tsv" \
    --output "${OUTPUT_DIR}/final/fusion_orf_annotation.tsv.gz"

python "${SCRIPT_DIR}/select_junction_orfs.py" \
    --annotation "${OUTPUT_DIR}/final/fusion_orf_annotation.tsv.gz" \
    --peptides "${TD_PEP}" \
    --cds "${TD_CDS}" \
    --output-peptides "${OUTPUT_DIR}/final/fusion_junction_orfs.pep.fa" \
    --output-cds "${OUTPUT_DIR}/final/fusion_junction_orfs.cds.fa"

echo "[$(date)] Step 7/8: InterProScan on junction-crossing proteins"
if [[ "${RUN_INTERPROSCAN}" == "1" ]]; then
    if [[ ! -x "${INTERPROSCAN}" ]]; then
        echo "ERROR: InterProScan executable not found: ${INTERPROSCAN}" >&2
        exit 2
    fi
    "${INTERPROSCAN}" \
        -i "${OUTPUT_DIR}/final/fusion_junction_orfs.pep.fa" \
        -f TSV,GFF3,JSON \
        -goterms -pa \
        -cpu "${THREADS}" \
        -b "${OUTPUT_DIR}/domains/fusion_junction_orfs.interproscan"
else
    echo "Lite mode: skipping InterProScan; Pfam domain results are already available."
fi

echo "[$(date)] Step 8/8: record checksums and software versions"
{
    echo -e "item\tvalue"
    echo -e "run_date\t$(date --iso-8601=seconds)"
    echo -e "host\t$(hostname)"
    echo -e "threads\t${THREADS}"
    echo -e "run_interproscan\t${RUN_INTERPROSCAN}"
    echo -e "transdecoder\t$(TransDecoder.Predict --version 2>&1 | head -n 1 || true)"
    echo -e "diamond\t$(diamond version 2>&1 | head -n 1)"
    echo -e "hmmer\t$(hmmscan -h 2>&1 | grep -m1 '^# HMMER' || true)"
    echo -e "swissprot_md5\t$(md5sum "${SWISSPROT_FASTA}" | cut -d' ' -f1)"
    echo -e "pfam_md5\t$(md5sum "${PFAM_HMM}" | cut -d' ' -f1)"
} > "${OUTPUT_DIR}/final/run_metadata.tsv"

echo "[$(date)] Completed. Results: ${OUTPUT_DIR}/final"
