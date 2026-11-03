#!/usr/bin/env bash
set -euo pipefail

# Lightweight database set for the first-pass workflow:
#   1. reviewed human Swiss-Prot only (rather than all UniProt proteins)
#   2. Pfam-A HMM profiles only (rather than the full InterProScan bundle)

BASE="${1:-/data4/cxk/longread_data/databases_lite}"
THREADS="${SLURM_CPUS_PER_TASK:-8}"
UNIPROT_DIR="${BASE}/uniprot"
PFAM_DIR="${BASE}/Pfam"
mkdir -p "${UNIPROT_DIR}" "${PFAM_DIR}"

for command_name in curl gzip md5sum awk; do
    if ! command -v "${command_name}" >/dev/null 2>&1; then
        echo "ERROR: required command not found: ${command_name}" >&2
        exit 2
    fi
done

UNIPROT_URL='https://rest.uniprot.org/uniprotkb/stream?compressed=true&format=fasta&query=%28proteome%3AUP000005640%29%20AND%20%28reviewed%3Atrue%29'
UNIPROT_GZ="${UNIPROT_DIR}/uniprot_sprot_human.fasta.gz"
UNIPROT_FA="${UNIPROT_DIR}/uniprot_sprot_human.fasta"

echo "[$(date)] Downloading reviewed human Swiss-Prot..."
curl --fail --location --retry 5 --retry-delay 10 \
    --continue-at - --output "${UNIPROT_GZ}" "${UNIPROT_URL}"
gzip -t "${UNIPROT_GZ}"
gzip -dc "${UNIPROT_GZ}" > "${UNIPROT_FA}.tmp"
mv "${UNIPROT_FA}.tmp" "${UNIPROT_FA}"
curl --silent --show-error --head "${UNIPROT_URL}" \
    > "${UNIPROT_DIR}/uniprot_download_headers.txt" || true
grep -c '^>' "${UNIPROT_FA}" > "${UNIPROT_DIR}/protein_count.txt"
md5sum "${UNIPROT_GZ}" "${UNIPROT_FA}" > "${UNIPROT_DIR}/local_md5.txt"

PFAM_BASE='https://ftp.ebi.ac.uk/pub/databases/Pfam/current_release'
PFAM_GZ="${PFAM_DIR}/Pfam-A.hmm.gz"
PFAM_HMM="${PFAM_DIR}/Pfam-A.hmm"

echo "[$(date)] Downloading Pfam-A (about 399 MB compressed)..."
curl --fail --location --retry 5 --retry-delay 10 \
    --continue-at - --output "${PFAM_GZ}" "${PFAM_BASE}/Pfam-A.hmm.gz"
curl --fail --location --retry 5 --retry-delay 10 \
    --output "${PFAM_DIR}/md5_checksums" "${PFAM_BASE}/md5_checksums"

expected_md5="$(awk '$2 == "Pfam-A.hmm.gz" || $2 == "./Pfam-A.hmm.gz" {print $1}' "${PFAM_DIR}/md5_checksums")"
observed_md5="$(md5sum "${PFAM_GZ}" | awk '{print $1}')"
if [[ -z "${expected_md5}" || "${expected_md5}" != "${observed_md5}" ]]; then
    echo "ERROR: Pfam-A checksum failed: expected=${expected_md5:-missing}, observed=${observed_md5}" >&2
    exit 3
fi
gzip -t "${PFAM_GZ}"
gzip -dc "${PFAM_GZ}" > "${PFAM_HMM}.tmp"
mv "${PFAM_HMM}.tmp" "${PFAM_HMM}"

if command -v hmmpress >/dev/null 2>&1; then
    echo "[$(date)] Indexing Pfam-A with hmmpress..."
    hmmpress -f "${PFAM_HMM}"
else
    echo "WARNING: hmmpress is not installed; the analysis job will index Pfam-A later." >&2
fi

cat > "${BASE}/README.download.txt" <<EOF
Downloaded: $(date --iso-8601=seconds)
Human proteome: UP000005640
UniProt selection: reviewed:true
Swiss-Prot proteins: $(cat "${UNIPROT_DIR}/protein_count.txt")
Pfam source: ${PFAM_BASE}/Pfam-A.hmm.gz
Pfam compressed MD5: ${observed_md5}
InterProScan: not downloaded (lite mode)
EOF

echo "[$(date)] Lite databases are ready under ${BASE}"
du -sh "${UNIPROT_DIR}" "${PFAM_DIR}"
