#!/usr/bin/env python3
"""Import one preferred read-derived sequence for every HC isoform."""
from __future__ import annotations

import argparse
import csv
import gzip
import re
import sqlite3
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

ATTR_RE = re.compile(r'(\w+) "([^"]*)"')


def rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def fasta(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        header, parts = None, []
        for line in handle:
            line = line.strip()
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(parts)
                header, parts = line[1:].split(None, 1)[0], []
            elif header is not None:
                parts.append(line)
        if header is not None:
            yield header, "".join(parts)


def selected_fasta(path, wanted):
    return {name: sequence for name, sequence in fasta(path) if name in wanted}


def cigar_boundary(cigar, query_start, target_start, query_boundary):
    """Project a zero-based query boundary through a minimap2 cg CIGAR.

    A boundary inside an insertion relative to the consensus is deliberately
    rejected because it has no unique target coordinate.
    """
    query_pos, target_pos = query_start, target_start
    for length_text, operation in re.findall(r"(\d+)([MIDNSHP=X])", cigar):
        length = int(length_text)
        consumes_query = operation in "MI=S X".replace(" ", "")
        consumes_target = operation in "MDN=X"
        if consumes_query and query_pos <= query_boundary <= query_pos + length:
            if not consumes_target:
                return None
            return target_pos + (query_boundary - query_pos)
        if consumes_query:
            query_pos += length
        if consumes_target:
            target_pos += length
    return None


def alignment_projections(rows_by_feature, sequences, raw_sequences, raw_offsets, minimap2):
    if not minimap2:
        return {}
    token_by_feature = {feature_id: f"seq{i}" for i, feature_id in enumerate(rows_by_feature, 1)}
    feature_by_token = {token: feature_id for feature_id, token in token_by_feature.items()}
    expected = {}
    with tempfile.TemporaryDirectory(prefix="fusion-breakpoint-") as temporary:
        temporary = Path(temporary)
        references, queries = temporary / "consensus.fa", temporary / "representative.fa"
        with references.open("w", encoding="ascii") as ref_handle, queries.open("w", encoding="ascii") as query_handle:
            for feature_id, row in rows_by_feature.items():
                if row["read_sequence_type"] != "READ_CONSENSUS":
                    continue
                raw_id = row.get("_representative_raw_id", "")
                raw_sequence = raw_sequences.get(raw_id)
                raw_info = raw_offsets.get(raw_id)
                consensus = sequences.get(row["read_sequence_id"])
                if not raw_sequence or not raw_info or not consensus:
                    continue
                raw_offset, fusion_strand = raw_info
                token = token_by_feature[feature_id]
                ref_handle.write(f">{token}\n{consensus}\n")
                query_handle.write(f">{token}\n{raw_sequence}\n")
                expected[token] = (len(raw_sequence), raw_offset, fusion_strand)
        command = [minimap2, "-x", "map-ont", "-c", "--eqx", "--secondary=no", str(references), str(queries)]
        completed = subprocess.run(command, check=True, text=True, capture_output=True)
    projected = {}
    for line in completed.stdout.splitlines():
        fields = line.split("\t")
        if len(fields) < 12 or fields[0] != fields[5] or fields[0] not in expected:
            continue
        tags = {tag[:2]: tag[5:] for tag in fields[12:] if len(tag) > 5 and tag[2:5] == ":Z:"}
        cigar = tags.get("cg")
        if not cigar:
            continue
        query_length, raw_offset, fusion_strand = expected[fields[0]]
        query_start, query_end = int(fields[2]), int(fields[3])
        target_start = int(fields[7])
        identity = int(fields[9]) / max(1, int(fields[10]))
        if fields[4] == "+":
            oriented_start, oriented_boundary = query_start, raw_offset
        else:
            oriented_start, oriented_boundary = query_length - query_end, query_length - raw_offset
        if identity < 0.80 or not (oriented_start <= oriented_boundary <= oriented_start + (query_end - query_start)):
            continue
        boundary = cigar_boundary(cigar, oriented_start, target_start, oriented_boundary)
        if boundary is not None:
            reverse_consensus = (fields[4] == "+") != (fusion_strand == "+")
            projected[feature_by_token[fields[0]]] = (boundary, reverse_consensus)
    return projected


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def reverse_complement(sequence):
    return sequence.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def candidate_rank(row):
    return (
        row["read_sequence_type"] == "READ_CONSENSUS",
        integer(row["recovered_support_reads"]),
        integer(row["sample_support_reads"]),
        -abs(integer(row["read_sequence_length"]) - integer(row["sequence_length"])),
        row["sample_id"],
    )


def breakpoint_parts(breakpoint_id):
    parts = breakpoint_id.split("|")
    return (parts[-2], parts[-1]) if len(parts) >= 2 else ("", "")


def local_breakpoints(sample_dir, wanted):
    files = list(sample_dir.glob("*.ctat-LR-fusion.fusion_predictions.preliminary.tsv"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            key = (row.get("#FusionName", ""), row.get("LeftBreakpoint", ""), row.get("RightBreakpoint", ""))
            if key in wanted:
                result[key] = (integer(row.get("LeftLocalBreakpoint")), integer(row.get("RightLocalBreakpoint")))
    return result


def nr_metadata(sample_dir, wanted):
    files = list(sample_dir.glob("*.fusion_isoforms.nr_metadata.tsv"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("nr_isoform_id") in wanted:
                result[row["nr_isoform_id"]] = row
    return result


def raw_read_offsets(sample_dir, wanted_by_read, locals_by_key):
    files = list(sample_dir.glob("*.fusion_isoforms.raw_blocks.gtf"))
    result = {}
    if not files:
        return result
    with files[0].open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            fields = line.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] != "exon":
                continue
            attrs = dict(ATTR_RE.findall(fields[8]))
            raw_id = attrs.get("transcript_id", "")
            row = wanted_by_read.get(raw_id)
            if row is None:
                continue
            left_bp, right_bp = breakpoint_parts(row["breakpoint_id"])
            local = locals_by_key.get((row["fusion_name"], left_bp, right_bp))
            if not local:
                continue
            start, end = integer(fields[3]), integer(fields[4])
            if end == local[0]:
                if fields[6] == "-":
                    result[raw_id] = (max(1, integer(attrs.get("target_start")) - 1), "-")
                else:
                    result[raw_id] = (integer(attrs.get("target_end")), "+")
    return result


def rescue_by_breakpoint_motif(connection, flank=12):
    """Rescue unresolved offsets with a unique, breakpoint-specific motif.

    The motif must be observed in at least two independently projected
    isoforms of the same genomic breakpoint.  Both orientations are searched;
    ambiguous or repeated matches are left unresolved.
    """
    trusted = defaultdict(list)
    query = """SELECT i.breakpoint_id, s.isoform_id, s.support_reads,
                      s.breakpoint_offset, s.sequence
               FROM isoform_sequence s JOIN isoform i USING (isoform_id)
               WHERE s.breakpoint_mapping_method IN
                     ('ALIGNMENT_PROJECTED', 'EXACT_SINGLE_READ')"""
    for breakpoint_id, isoform_id, support, boundary, sequence in connection.execute(query):
        if boundary is None or boundary < flank or boundary + flank > len(sequence):
            continue
        motif = sequence[boundary - flank:boundary + flank].upper()
        trusted[breakpoint_id].append((motif, integer(support), isoform_id))

    anchors = {}
    for breakpoint_id, observations in trusted.items():
        by_motif = defaultdict(list)
        for motif, support, isoform_id in observations:
            by_motif[motif].append((support, isoform_id))
        motif, evidence = max(by_motif.items(), key=lambda item: (sum(x[0] for x in item[1]), len(item[1])))
        if len({isoform_id for _, isoform_id in evidence}) >= 2:
            anchors[breakpoint_id] = motif

    rescued = 0
    unresolved = """SELECT i.breakpoint_id, s.isoform_id, s.sequence
                    FROM isoform_sequence s JOIN isoform i USING (isoform_id)
                    WHERE s.breakpoint_offset IS NULL"""
    for breakpoint_id, isoform_id, sequence in connection.execute(unresolved).fetchall():
        motif = anchors.get(breakpoint_id)
        if not motif:
            continue
        forward = [m.start() for m in re.finditer(f"(?={re.escape(motif)})", sequence.upper())]
        reversed_sequence = reverse_complement(sequence)
        reverse_hits = [m.start() for m in re.finditer(f"(?={re.escape(motif)})", reversed_sequence.upper())]
        if len(forward) + len(reverse_hits) != 1:
            continue
        if forward:
            normalized, boundary = sequence, forward[0] + flank
        else:
            normalized, boundary = reversed_sequence, reverse_hits[0] + flank
        connection.execute("""UPDATE isoform_sequence
                              SET sequence=?, breakpoint_offset=?,
                                  breakpoint_mapping_method='BREAKPOINT_MOTIF_RESCUED'
                              WHERE isoform_id=?""", (normalized, boundary, isoform_id))
        rescued += 1
    return rescued


def flag_ambiguous_junction_motifs(connection, flank=12):
    """Remove asserted offsets from consensuses containing repeated junctions."""
    trusted = defaultdict(list)
    for row in connection.execute("""SELECT i.breakpoint_id, s.isoform_id,
               s.support_reads, s.breakpoint_offset, s.sequence
               FROM isoform_sequence s JOIN isoform i USING (isoform_id)
               WHERE s.breakpoint_mapping_method IN
               ('ALIGNMENT_PROJECTED', 'EXACT_SINGLE_READ')"""):
        breakpoint_id, isoform_id, support, boundary, sequence = row
        if boundary is not None and boundary >= flank and boundary + flank <= len(sequence):
            trusted[breakpoint_id].append(
                (sequence[boundary-flank:boundary+flank].upper(), integer(support), isoform_id)
            )
    anchors = {}
    for breakpoint_id, observations in trusted.items():
        grouped = defaultdict(list)
        for motif, support, isoform_id in observations:
            grouped[motif].append((support, isoform_id))
        motif, evidence = max(grouped.items(), key=lambda item: (sum(x[0] for x in item[1]), len(item[1])))
        if len({isoform_id for _, isoform_id in evidence}) >= 2:
            anchors[breakpoint_id] = motif

    flagged, previously_located = 0, 0
    candidates = connection.execute("""SELECT i.breakpoint_id, s.isoform_id,
                  s.breakpoint_offset, s.sequence
                  FROM isoform_sequence s JOIN isoform i USING (isoform_id)""").fetchall()
    for breakpoint_id, isoform_id, boundary, sequence in candidates:
        motif = anchors.get(breakpoint_id)
        if not motif:
            continue
        reverse_motif = reverse_complement(motif)
        forward_count = sequence.upper().count(motif)
        reverse_count = 0 if reverse_motif == motif else sequence.upper().count(reverse_motif)
        if forward_count + reverse_count <= 1:
            continue
        previously_located += boundary is not None
        connection.execute("""UPDATE isoform_sequence
                              SET breakpoint_offset=NULL,
                                  breakpoint_mapping_method='AMBIGUOUS_MULTIPLE_JUNCTION_MOTIFS'
                              WHERE isoform_id=?""", (isoform_id,))
        flagged += 1
    return flagged, previously_located


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--catalog", default="analysis_WithoutNormalSample/result/05.isoform_sequences/05_hc_read_derived_sequence_catalog.tsv.gz")
    parser.add_argument("--fasta", default="analysis_WithoutNormalSample/result/05.isoform_sequences/05_hc_read_derived_sequences.fa.gz")
    parser.add_argument("--metadata-root", default="data/metadata")
    parser.add_argument("--minimap2", default="", help="minimap2 executable used for exact read-to-consensus breakpoint projection")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    database, catalog, fasta_path, metadata_root = [(root / value).resolve() for value in (args.database, args.catalog, args.fasta, args.metadata_root)]
    csv.field_size_limit(100_000_000)

    best = {}
    for row in rows(catalog):
        if row["read_sequence_status"] != "PASS" or not row["read_sequence_id"]:
            continue
        current = best.get(row["feature_id"])
        if current is None or candidate_rank(row) > candidate_rank(current):
            best[row["feature_id"]] = row
    wanted_ids = {row["read_sequence_id"] for row in best.values()}
    sequences = {sequence_id: sequence for sequence_id, sequence in fasta(fasta_path) if sequence_id in wanted_ids}
    if len(sequences) != len(wanted_ids):
        raise RuntimeError(f"Missing selected FASTA records: {len(wanted_ids) - len(sequences)}")

    by_sample = defaultdict(list)
    for row in best.values():
        by_sample[row["sample_id"]].append(row)
    offsets, raw_sequences = {}, {}
    for sample, sample_rows in by_sample.items():
        core = metadata_root / sample / "core"
        metadata = nr_metadata(core, {row["nr_isoform_id"] for row in sample_rows})
        keys = set()
        wanted_by_read = {}
        for row in sample_rows:
            meta = metadata.get(row["nr_isoform_id"], {})
            left_bp = meta.get("left_breakpoint", "")
            right_bp = meta.get("right_breakpoint", "")
            raw_id = meta.get("representative_raw_id", "")
            row["_representative_raw_id"] = raw_id
            row["_representative_raw_length"] = integer(meta.get("representative_sequence_length"))
            keys.add((row["fusion_name"], left_bp, right_bp))
            if raw_id:
                wanted_by_read[raw_id] = row
        local = local_breakpoints(core, keys)
        offsets.update(raw_read_offsets(core, wanted_by_read, local))
        raw_files = list(core.glob("*.fusion_isoforms.raw_reads.fa")) + list(core.glob("*.fusion_isoforms.raw_reads.fa.gz"))
        if raw_files:
            raw_sequences.update(selected_fasta(raw_files[0], set(wanted_by_read)))

    projections = alignment_projections(best, sequences, raw_sequences, offsets, args.minimap2)

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("""CREATE TABLE IF NOT EXISTS isoform_sequence (
        isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
        sequence_id TEXT NOT NULL UNIQUE, sample_id TEXT NOT NULL REFERENCES sample(sample_id),
        nr_isoform_id TEXT NOT NULL, sequence_type TEXT NOT NULL,
        consensus_method TEXT NOT NULL, support_reads INTEGER NOT NULL,
        sequence_length INTEGER NOT NULL, breakpoint_offset INTEGER,
        breakpoint_mapping_method TEXT NOT NULL, sequence TEXT NOT NULL)""")
    connection.execute("DELETE FROM isoform_sequence")
    inserted, located = 0, 0
    for feature_id, row in best.items():
        sequence = sequences[row["read_sequence_id"]]
        raw_info = offsets.get(row.get("_representative_raw_id", ""))
        raw_offset = raw_info[0] if raw_info else None
        raw_fusion_strand = raw_info[1] if raw_info else None
        raw_length = integer(row.get("_representative_raw_length"))
        if feature_id in projections:
            boundary, reverse_sequence = projections[feature_id]
            if reverse_sequence:
                sequence = reverse_complement(sequence)
                boundary = len(sequence) - boundary
            boundary = max(1, min(len(sequence) - 1, boundary))
            method = "ALIGNMENT_PROJECTED"
            located += 1
        elif raw_offset and raw_length and row["read_sequence_type"] == "SINGLE_READ":
            # A singleton is the original read, so the raw-read target coordinate
            # is an exact sequence coordinate.  A SPOA consensus can contain
            # insertions/deletions relative to its representative read; scaling
            # the coordinate by the two sequence lengths is therefore not a
            # valid breakpoint projection.
            boundary = raw_offset
            if raw_fusion_strand == "-":
                sequence = reverse_complement(sequence)
                boundary = len(sequence) - boundary
            boundary = max(1, min(len(sequence) - 1, boundary))
            method = "EXACT_SINGLE_READ"
            located += 1
        else:
            boundary = None
            method = (
                "REQUIRES_READ_TO_CONSENSUS_ALIGNMENT"
                if raw_offset and row["read_sequence_type"] == "READ_CONSENSUS"
                else "UNRESOLVED"
            )
        connection.execute("INSERT INTO isoform_sequence VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            feature_id, row["read_sequence_id"], row["sample_id"], row["nr_isoform_id"],
            row["read_sequence_type"], row["read_consensus_method"], integer(row["recovered_support_reads"]),
            len(sequence), boundary, method, sequence,
        ))
        inserted += 1
    rescued = rescue_by_breakpoint_motif(connection)
    located += rescued
    ambiguous, ambiguous_located = flag_ambiguous_junction_motifs(connection)
    located -= ambiguous_located
    connection.commit()
    connection.close()
    print(f"Imported isoform sequences: {inserted:,}")
    print(f"Breakpoint offsets located: {located:,}")
    print(f"Breakpoint offsets unresolved: {inserted - located:,}")
    print(f"Breakpoint offsets rescued by motif: {rescued:,}")
    print(f"Ambiguous multiple-junction consensuses: {ambiguous:,}")


if __name__ == "__main__":
    main()
