#!/usr/bin/env python3
"""Build read-derived consensus sequences for CTAT-LR fusion isoforms.

The retained project metadata contain the raw reads assigned to each local NR
isoform, but usually no longer contain CTAT's synthetic fusion reference.  This
script therefore makes *read consensus* sequences only; it never labels them as
reference-derived sequences.

Inputs expected below each ``<metadata-root>/<sample>/core`` directory::

    <sample>.fusion_isoforms.raw_reads.fa[.gz]
    <sample>.fusion_isoforms.nr.gtf[.gz]

The NR GTF ``support_raw_ids`` attribute supplies cluster membership.  Clusters
with at least two recovered reads are passed to SPOA.  Singleton clusters retain
their observed read and are explicitly labelled ``SINGLE_READ`` rather than
consensus.  Per-sample atomic checkpoints make interrupted runs resumable, and
independent SPOA jobs are executed concurrently within each sample.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


ATTRIBUTE_RE = re.compile(r'\s*([^;\s]+)\s+"([^"]*)"\s*;?')
csv.field_size_limit(10_000_000)

FIELDS = [
    "sample_id", "nr_isoform_id", "fusion_name", "left_gene", "right_gene",
    "left_breakpoint", "right_breakpoint", "splice_type", "strand",
    "declared_support_reads", "listed_support_reads", "recovered_support_reads",
    "missing_support_reads", "sequence_type", "consensus_method", "sequence_length",
    "status", "reason", "support_raw_ids", "missing_raw_ids",
]


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def fasta_iter(path: Path):
    header = None
    chunks = []
    with open_text(path) as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(chunks).upper()
                header, chunks = line[1:].strip(), []
            else:
                chunks.append(line)
    if header is not None:
        yield header, "".join(chunks).upper()


def wrap(sequence: str, width: int = 80):
    for start in range(0, len(sequence), width):
        yield sequence[start : start + width]


def parse_attributes(text: str):
    return {match.group(1): match.group(2) for match in ATTRIBUTE_RE.finditer(text)}


def locate(core: Path, sample: str, stem: str):
    candidates = (
        core / f"{sample}.{stem}",
        core / stem,
        core / f"{sample}.{stem}.gz",
        core / f"{stem}.gz",
    )
    return next((path for path in candidates if path.is_file()), None)


def read_sample_ids(path: Path | None, metadata_root: Path):
    if path is None:
        return sorted(item.name for item in metadata_root.iterdir() if item.is_dir())
    with open_text(path) as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if not reader.fieldnames or "sample_id" not in reader.fieldnames:
            raise ValueError(f"sample_id column is missing from {path}")
        return list(dict.fromkeys((row.get("sample_id") or "").strip() for row in reader if (row.get("sample_id") or "").strip()))


def load_clusters(gtf_path: Path):
    clusters = []
    with open_text(gtf_path) as handle:
        for line in handle:
            if not line.strip() or line.startswith("#"):
                continue
            columns = line.rstrip("\n").split("\t")
            if len(columns) < 9 or columns[2] != "transcript":
                continue
            attrs = parse_attributes(columns[8])
            isoform_id = attrs.get("transcript_id", "")
            support_ids = [value for value in attrs.get("support_raw_ids", "").split(",") if value]
            if not isoform_id:
                continue
            clusters.append(
                {
                    "nr_isoform_id": isoform_id,
                    "fusion_name": attrs.get("fusion_name", attrs.get("gene_id", "")),
                    "left_gene": attrs.get("left_gene", ""),
                    "right_gene": attrs.get("right_gene", ""),
                    "left_breakpoint": attrs.get("left_breakpoint", ""),
                    "right_breakpoint": attrs.get("right_breakpoint", ""),
                    "splice_type": attrs.get("splice_type", ""),
                    "strand": columns[6],
                    "declared_support_reads": int(attrs.get("support_read_count", len(support_ids)) or 0),
                    "representative_raw_id": attrs.get("representative_raw_id", ""),
                    "support_raw_ids": support_ids,
                }
            )
    return clusters


def read_raw_sequences(path: Path):
    sequences = {}
    duplicate_ids = set()
    for header, sequence in fasta_iter(path):
        read_id = header.split()[0]
        if read_id in sequences:
            duplicate_ids.add(read_id)
        else:
            sequences[read_id] = sequence
    if duplicate_ids:
        preview = ", ".join(sorted(duplicate_ids)[:5])
        raise ValueError(f"duplicate FASTA IDs in {path}: {preview}")
    return sequences


def parse_spoa_consensus(stdout: str):
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        return ""
    if lines[0].startswith(">"):
        return "".join(line for line in lines[1:] if not line.startswith(">")).upper()
    # Kept for compatibility with older builds that printed sequence only.
    return "".join(lines).upper()


def run_spoa(spoa: str, read_items, temp_dir: Path, token: str, algorithm: int):
    input_path = temp_dir / f"{token}.reads.fa"
    try:
        with input_path.open("w", encoding="utf-8", newline="\n") as handle:
            for read_id, sequence in read_items:
                handle.write(f">{read_id}\n")
                for line in wrap(sequence):
                    handle.write(line + "\n")
        command = [spoa, "-l", str(algorithm), "-r", "0", "-s", str(input_path)]
        completed = subprocess.run(command, text=True, capture_output=True, check=False)
        if completed.returncode:
            message = completed.stderr.strip() or f"SPOA exited with code {completed.returncode}"
            raise RuntimeError(message)
        consensus = parse_spoa_consensus(completed.stdout)
        if not consensus or any(base not in "ACGTN" for base in consensus):
            raise RuntimeError("SPOA returned an empty or invalid consensus")
        return consensus
    finally:
        # The previous implementation kept every cluster FASTA until the whole
        # 167-sample run ended.  Removing it immediately prevents progressively
        # slower I/O and excessive temporary-disk consumption.
        input_path.unlink(missing_ok=True)


def write_fasta_record(handle, sequence_id: str, sequence: str, fields: dict):
    annotations = " ".join(f"{key}={str(value).replace(' ', '_')}" for key, value in fields.items())
    handle.write(f">{sequence_id} {annotations}\n")
    for line in wrap(sequence):
        handle.write(line + "\n")


def sample_paths(parts_dir: Path, sample: str):
    """Return stable per-sample checkpoint paths."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sample)
    return {
        "audit": parts_dir / f"{safe}.audit.tsv.gz",
        "fasta": parts_dir / f"{safe}.fa.gz",
        "failures": parts_dir / f"{safe}.failures.tsv.gz",
        "done": parts_dir / f"{safe}.done.json",
    }


def input_signature(raw_path: Path, gtf_path: Path, args):
    """Fingerprint inputs and consensus-affecting options for safe resume."""
    payload = {
        "raw": [str(raw_path.resolve()), raw_path.stat().st_size, raw_path.stat().st_mtime_ns],
        "gtf": [str(gtf_path.resolve()), gtf_path.stat().st_size, gtf_path.stat().st_mtime_ns],
        "spoa_algorithm": args.spoa_algorithm,
        "singletons": args.singletons,
        "format_version": 2,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def completed_checkpoint(paths, signature):
    if not paths["done"].is_file():
        return None
    try:
        state = json.loads(paths["done"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    required = (paths["audit"], paths["fasta"], paths["failures"])
    if state.get("signature") != signature or not all(path.is_file() for path in required):
        return None
    return state


def atomic_json(path: Path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def base_row(sample, cluster, listed_ids, recovered, missing):
    row = {key: cluster.get(key, "") for key in FIELDS}
    row.update(
        sample_id=sample,
        listed_support_reads=len(listed_ids),
        recovered_support_reads=len(recovered),
        missing_support_reads=len(missing),
        support_raw_ids=",".join(listed_ids),
        missing_raw_ids=",".join(missing),
    )
    return row


def spoa_cluster(sample, cluster, recovered, spoa_path, temp_dir, algorithm):
    row = base_row(sample, cluster, list(dict.fromkeys(cluster["support_raw_ids"])), recovered, [])
    token = hashlib.sha1(f"{sample}\0{cluster['nr_isoform_id']}".encode()).hexdigest()[:16]
    try:
        sequence = run_spoa(spoa_path, recovered, temp_dir, token, algorithm)
        row.update(
            status="PASS", reason=".", sequence_type="READ_CONSENSUS",
            consensus_method=("SPOA_SEMIGLOBAL_STRAND_AMBIGUOUS" if algorithm == 2
                              else f"SPOA_ALGORITHM_{algorithm}"),
            sequence_length=len(sequence),
        )
        return row, sequence
    except Exception as exc:
        row.update(status="FAILED", reason=f"SPOA_ERROR:{exc}", sequence_type="UNAVAILABLE")
        return row, ""


def process_sample(sample, raw_path, gtf_path, paths, signature, args, spoa_path, temp_dir):
    """Process one sample and publish its checkpoint atomically."""
    raw_sequences = read_raw_sequences(raw_path)
    clusters = load_clusters(gtf_path)
    temporary_paths = {key: value.with_suffix(value.suffix + ".tmp")
                       for key, value in paths.items() if key != "done"}
    counts = Counter(clusters=len(clusters))

    try:
        with gzip.open(temporary_paths["audit"], "wt", compresslevel=1, encoding="utf-8", newline="") as audit_out, \
             gzip.open(temporary_paths["fasta"], "wt", compresslevel=1, encoding="utf-8", newline="\n") as fasta_out, \
             gzip.open(temporary_paths["failures"], "wt", compresslevel=1, encoding="utf-8", newline="") as failure_out:
            audit_writer = csv.DictWriter(audit_out, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            failure_writer = csv.DictWriter(failure_out, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            audit_writer.writeheader(); failure_writer.writeheader()
            pending = []
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs)
            try:
                for cluster in clusters:
                    listed_ids = list(dict.fromkeys(cluster["support_raw_ids"]))
                    recovered = [(read_id, raw_sequences[read_id]) for read_id in listed_ids if read_id in raw_sequences]
                    missing = [read_id for read_id in listed_ids if read_id not in raw_sequences]
                    if missing:
                        row = base_row(sample, cluster, listed_ids, recovered, missing)
                        row.update(status="FAILED", reason="INCOMPLETE_CLUSTER_READS", sequence_type="UNAVAILABLE")
                        audit_writer.writerow(row); failure_writer.writerow(row); counts["failed"] += 1
                    elif len(recovered) >= 2:
                        pending.append(executor.submit(
                            spoa_cluster, sample, cluster, recovered, spoa_path,
                            temp_dir, args.spoa_algorithm,
                        ))
                    elif len(recovered) == 1 and args.singletons == "retain":
                        sequence = recovered[0][1]
                        row = base_row(sample, cluster, listed_ids, recovered, missing)
                        row.update(
                            status="PASS", reason=".", sequence_type="SINGLE_READ",
                            consensus_method="NONE_SINGLE_OBSERVED_READ", sequence_length=len(sequence),
                        )
                        audit_writer.writerow(row)
                        write_fasta_record(fasta_out, f"{sample}|{cluster['nr_isoform_id']}", sequence, {
                            "sample": sample, "fusion": cluster["fusion_name"], "type": "SINGLE_READ",
                            "support_reads": 1, "splice_type": cluster["splice_type"],
                        })
                        counts["single"] += 1; counts["fasta_records"] += 1
                    elif len(recovered) == 1:
                        row = base_row(sample, cluster, listed_ids, recovered, missing)
                        row.update(status="SKIPPED", reason="SINGLETON_SKIPPED", sequence_type="SINGLE_READ")
                        audit_writer.writerow(row); counts["skipped"] += 1
                    else:
                        row = base_row(sample, cluster, listed_ids, recovered, missing)
                        row.update(status="FAILED", reason="NO_CLUSTER_READ_RECOVERED", sequence_type="UNAVAILABLE")
                        audit_writer.writerow(row); failure_writer.writerow(row); counts["failed"] += 1

                for future in concurrent.futures.as_completed(pending):
                    row, sequence = future.result()
                    audit_writer.writerow(row)
                    if row["status"] == "PASS":
                        write_fasta_record(fasta_out, f"{sample}|{row['nr_isoform_id']}", sequence, {
                            "sample": sample, "fusion": row["fusion_name"], "type": "READ_CONSENSUS",
                            "support_reads": row["recovered_support_reads"], "splice_type": row["splice_type"],
                        })
                        counts["consensus"] += 1; counts["fasta_records"] += 1
                    else:
                        failure_writer.writerow(row); counts["failed"] += 1
            finally:
                executor.shutdown(wait=True, cancel_futures=False)

        for key in ("audit", "fasta", "failures"):
            os.replace(temporary_paths[key], paths[key])
        state = {"sample_id": sample, "signature": signature, **dict(counts)}
        atomic_json(paths["done"], state)
        return state
    finally:
        for path in temporary_paths.values():
            path.unlink(missing_ok=True)


def tolerant_records(path, kind):
    """Yield records from a possibly truncated gzip produced by version 1."""
    try:
        if kind == "audit":
            with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
                yield from csv.DictReader(handle, delimiter="\t")
        else:
            yield from fasta_iter(path)
    except (EOFError, gzip.BadGzipFile, OSError) as exc:
        print(f"Legacy {kind} ended early ({exc}); complete samples before the truncation will be recovered.", file=sys.stderr)


def migrate_legacy_outputs(output_dir, parts_dir, sample_ids, args):
    """Recover complete samples from interrupted v1 monolithic gzip outputs."""
    legacy_audit = output_dir / "05_sample_isoform_read_consensus_audit.tsv.gz"
    legacy_fasta = output_dir / "05_sample_isoform_read_consensus.fa.gz"
    if not legacy_audit.is_file() or not legacy_fasta.is_file() or any(parts_dir.glob("*.done.json")):
        return 0
    print("Recovering completed samples from interrupted version-1 outputs...", file=sys.stderr)
    audit_counts, pass_counts, fasta_counts = Counter(), Counter(), Counter()

    audit_handles = {}
    try:
        for row in tolerant_records(legacy_audit, "audit"):
            sample = row.get("sample_id", "")
            if sample not in sample_ids:
                continue
            paths = sample_paths(parts_dir, sample)
            if sample not in audit_handles:
                handle = gzip.open(paths["audit"], "wt", compresslevel=1, encoding="utf-8", newline="")
                writer = csv.DictWriter(handle, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
                writer.writeheader(); audit_handles[sample] = (handle, writer)
            audit_handles[sample][1].writerow(row)
            audit_counts[sample] += 1
            if row.get("status") == "PASS":
                pass_counts[sample] += 1
    finally:
        for handle, _ in audit_handles.values():
            handle.close()

    fasta_handles = {}
    try:
        for header, sequence in tolerant_records(legacy_fasta, "fasta"):
            sample = header.split("|", 1)[0]
            if sample not in sample_ids:
                continue
            paths = sample_paths(parts_dir, sample)
            if sample not in fasta_handles:
                fasta_handles[sample] = gzip.open(paths["fasta"], "wt", compresslevel=1, encoding="utf-8", newline="\n")
            fasta_handles[sample].write(f">{header}\n")
            for line in wrap(sequence):
                fasta_handles[sample].write(line + "\n")
            fasta_counts[sample] += 1
    finally:
        for handle in fasta_handles.values():
            handle.close()

    recovered = 0
    for sample in sample_ids:
        paths = sample_paths(parts_dir, sample)
        core = args.metadata_root / sample / "core"
        raw_path = locate(core, sample, "fusion_isoforms.raw_reads.fa")
        gtf_path = locate(core, sample, "fusion_isoforms.nr.gtf")
        if not raw_path or not gtf_path:
            continue
        expected = len(load_clusters(gtf_path))
        if audit_counts[sample] == expected and fasta_counts[sample] == pass_counts[sample]:
            failed_rows = 0
            with gzip.open(paths["failures"], "wt", compresslevel=1, encoding="utf-8", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
                writer.writeheader()
                with gzip.open(paths["audit"], "rt", encoding="utf-8", newline="") as source:
                    for row in csv.DictReader(source, delimiter="\t"):
                        if row.get("status") == "FAILED":
                            writer.writerow(row); failed_rows += 1
            state = {
                "sample_id": sample,
                "signature": input_signature(raw_path, gtf_path, args),
                "clusters": expected,
                "consensus": sum(1 for row in read_tsv_rows(paths["audit"])
                                   if row.get("sequence_type") == "READ_CONSENSUS" and row.get("status") == "PASS"),
                "single": sum(1 for row in read_tsv_rows(paths["audit"])
                                if row.get("sequence_type") == "SINGLE_READ" and row.get("status") == "PASS"),
                "failed": failed_rows,
                "fasta_records": fasta_counts[sample],
                "recovered_from_legacy": True,
            }
            atomic_json(paths["done"], state); recovered += 1
        else:
            for key in ("audit", "fasta", "failures", "done"):
                paths[key].unlink(missing_ok=True)
    print(f"Recovered {recovered} complete samples; incomplete samples will be rerun.", file=sys.stderr)
    return recovered


def read_tsv_rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def merge_parts(sample_ids, parts_dir, output_dir):
    """Publish final monolithic files only after all sample checkpoints exist."""
    targets = {
        "audit": output_dir / "05_sample_isoform_read_consensus_audit.tsv.gz",
        "fasta": output_dir / "05_sample_isoform_read_consensus.fa.gz",
        "failures": output_dir / "05_sample_isoform_read_consensus_failures.tsv.gz",
    }
    temporary = {key: path.with_suffix(path.suffix + ".complete.tmp") for key, path in targets.items()}
    try:
        with gzip.open(temporary["audit"], "wt", compresslevel=1, encoding="utf-8", newline="") as audit_out, \
             gzip.open(temporary["fasta"], "wt", compresslevel=1, encoding="utf-8", newline="\n") as fasta_out, \
             gzip.open(temporary["failures"], "wt", compresslevel=1, encoding="utf-8", newline="") as failures_out:
            audit_writer = csv.DictWriter(audit_out, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            failure_writer = csv.DictWriter(failures_out, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            audit_writer.writeheader(); failure_writer.writeheader()
            for sample in sample_ids:
                paths = sample_paths(parts_dir, sample)
                for row in read_tsv_rows(paths["audit"]):
                    audit_writer.writerow(row)
                for row in read_tsv_rows(paths["failures"]):
                    failure_writer.writerow(row)
                with gzip.open(paths["fasta"], "rt", encoding="utf-8") as source:
                    shutil.copyfileobj(source, fasta_out, length=1024 * 1024)
        for key, path in targets.items():
            os.replace(temporary[key], path)
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)


def main():
    script_dir = Path(__file__).resolve().parent
    analysis_dir = script_dir.parent
    project_root = analysis_dir.parent

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata-root", type=Path, default=project_root / "data" / "metadata")
    parser.add_argument(
        "--sample-list",
        type=Path,
        default=analysis_dir / "result" / "00.cancer_samples" / "00_cancer_samples.tsv",
        help="TSV containing sample_id (default: the cancer-only sample inventory).",
    )
    parser.add_argument(
        "--scan-all-metadata",
        action="store_true",
        help="Ignore --sample-list and scan every sample directory under --metadata-root.",
    )
    parser.add_argument("--output-dir", type=Path, default=analysis_dir / "result" / "05.isoform_sequences")
    parser.add_argument("--spoa", default="spoa", help="SPOA executable name or path")
    parser.add_argument(
        "--spoa-algorithm",
        type=int,
        choices=(0, 1, 2),
        default=2,
        help="0 local, 1 global, 2 semi-global/overlap (default)",
    )
    parser.add_argument(
        "--singletons",
        choices=("retain", "skip"),
        default="retain",
        help="Retain single supported reads with sequence_type=SINGLE_READ, or skip them.",
    )
    parser.add_argument(
        "--jobs", "-j", type=int, default=min(8, os.cpu_count() or 1),
        help="Concurrent SPOA processes within each sample (default: min(8, CPU count)).",
    )
    parser.add_argument(
        "--no-resume", action="store_true",
        help="Ignore valid sample checkpoints and recompute every sample.",
    )
    parser.add_argument(
        "--no-legacy-recovery", action="store_true",
        help="Do not recover complete samples from interrupted version-1 gzip outputs.",
    )
    args = parser.parse_args()

    if args.scan_all_metadata:
        args.sample_list = None
    if not args.metadata_root.is_dir():
        parser.error(f"metadata root not found: {args.metadata_root}")
    if args.sample_list is not None and not args.sample_list.is_file():
        parser.error(f"sample list not found: {args.sample_list}")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")

    spoa_path = shutil.which(args.spoa) or (str(Path(args.spoa).resolve()) if Path(args.spoa).is_file() else None)
    if not spoa_path:
        parser.error(
            "SPOA was not found. Install it (for example: conda install -c bioconda spoa) "
            "or provide --spoa /absolute/path/to/spoa."
        )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    sample_ids = read_sample_ids(args.sample_list, args.metadata_root)
    # v2 uses low-compression atomic per-sample parts.  The versioned folder
    # avoids mistaking files left by an interrupted legacy migration for valid
    # checkpoints.
    parts_dir = args.output_dir / ".05_read_consensus_parts_v2"
    parts_dir.mkdir(parents=True, exist_ok=True)
    if not args.no_resume and not args.no_legacy_recovery:
        migrate_legacy_outputs(args.output_dir, parts_dir, sample_ids, args)

    counters = Counter()
    pending_samples = []
    for sample in sample_ids:
        core = args.metadata_root / sample / "core"
        raw_path = locate(core, sample, "fusion_isoforms.raw_reads.fa")
        gtf_path = locate(core, sample, "fusion_isoforms.nr.gtf")
        if raw_path is None or gtf_path is None:
            counters["missing_sample"] += 1
            print(f"Missing inputs for {sample}; it will remain pending.", file=sys.stderr)
            continue
        signature = input_signature(raw_path, gtf_path, args)
        paths = sample_paths(parts_dir, sample)
        state = None if args.no_resume else completed_checkpoint(paths, signature)
        if state:
            counters["resumed_samples"] += 1
            for key in ("clusters", "consensus", "single", "failed", "skipped", "fasta_records"):
                counters[key] += int(state.get(key, 0))
        else:
            pending_samples.append((sample, raw_path, gtf_path, paths, signature))

    print(
        f"Resume: {counters['resumed_samples']}/{len(sample_ids)} samples already complete; "
        f"{len(pending_samples)} samples to process with {args.jobs} parallel SPOA jobs.",
        file=sys.stderr,
    )
    with tempfile.TemporaryDirectory(prefix="fusion_consensus_") as temporary:
        temp_dir = Path(temporary)
        for sample, raw_path, gtf_path, paths, signature in pending_samples:
            try:
                state = process_sample(sample, raw_path, gtf_path, paths, signature, args, spoa_path, temp_dir)
            except Exception as exc:
                counters["sample_errors"] += 1
                print(f"FAILED sample {sample}: {exc}", file=sys.stderr)
                continue
            counters["new_samples"] += 1
            for key in ("clusters", "consensus", "single", "failed", "skipped", "fasta_records"):
                counters[key] += int(state.get(key, 0))
            complete = counters["resumed_samples"] + counters["new_samples"]
            print(
                f"Processed {complete:,}/{len(sample_ids):,} samples; "
                f"consensus={counters['consensus']:,}, single={counters['single']:,}, "
                f"failed={counters['failed']:,}",
                file=sys.stderr,
            )

    completed = []
    for sample in sample_ids:
        core = args.metadata_root / sample / "core"
        raw_path = locate(core, sample, "fusion_isoforms.raw_reads.fa")
        gtf_path = locate(core, sample, "fusion_isoforms.nr.gtf")
        if raw_path and gtf_path and completed_checkpoint(
                sample_paths(parts_dir, sample), input_signature(raw_path, gtf_path, args)):
            completed.append(sample)
    if len(completed) == len(sample_ids):
        print("All checkpoints complete; publishing merged gzip outputs...", file=sys.stderr)
        merge_parts(sample_ids, parts_dir, args.output_dir)
    else:
        print(
            f"Run incomplete: {len(completed)}/{len(sample_ids)} checkpoints complete. "
            "Rerun the same command to resume. Existing monolithic outputs were not replaced.",
            file=sys.stderr,
        )

    summary_path = args.output_dir / "05_read_consensus_summary.tsv"
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["metric", "value"])
        writer.writerow(["requested_samples", len(sample_ids)])
        writer.writerow(["completed_checkpoints", len(completed)])
        for key, value in sorted(counters.items()):
            writer.writerow([key, value])
        writer.writerow(["spoa", spoa_path])
        writer.writerow(["jobs", args.jobs])
        writer.writerow(["sample_list", args.sample_list or "ALL_METADATA_DIRECTORIES"])

    print(f"Completed: {args.output_dir}")
    print(f"Checkpoints: {len(completed):,}/{len(sample_ids):,}")
    print(f"Read consensuses so far: {counters['consensus']:,}")
    print(f"Retained singleton reads so far: {counters['single']:,}")
    print(f"Failed clusters so far: {counters['failed']:,}")


if __name__ == "__main__":
    main()
