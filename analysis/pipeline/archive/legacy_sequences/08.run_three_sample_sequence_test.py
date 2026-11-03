#!/usr/bin/env python3
"""Run a three-sample comparison of CTAT-native, step-06 and step-07 sequences.

This is an evaluation pipeline, not a replacement for HC calling.  Step 01 is
used only as the authoritative list of HC sample/isoform calls.  For each test
sample the program:

1. subsets the step-01 HC calls;
2. rebuilds the CTAT ``LR-FI_targets.fa/.gtf`` with the original CTAT utility;
3. verifies that every retained ``fusion_isoforms.nr.gtf`` exon fits the rebuilt
   synthetic contig and extracts the corresponding CTAT-reference sequence;
4. runs step 06 on the same three samples against GRCh38;
5. runs step 07 using the step-06 best-HC audit and matching annotation.

The three products are intentionally kept separate because they have different
evidence meanings.  Existing production results are never overwritten.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path


ATTR_RE = re.compile(r'([^;\s]+)\s+"([^"]*)"')


def open_text(path: Path, mode: str = "rt"):
    if str(path).endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8", newline="")
    return path.open(mode.replace("t", ""), encoding="utf-8", newline="")


def run(command: list[str], log: Path | None = None) -> None:
    print("+ " + " ".join(map(str, command)), flush=True)
    if log is None:
        subprocess.run(command, check=True)
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write("+ " + " ".join(map(str, command)) + "\n")
        handle.flush()
        subprocess.run(command, check=True, stdout=handle, stderr=subprocess.STDOUT)


def parse_attrs(text: str) -> dict[str, str]:
    return dict(ATTR_RE.findall(text))


def read_fasta(path: Path) -> dict[str, str]:
    records: dict[str, list[str]] = {}
    name = ""
    with open_text(path) as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                continue
            if line.startswith(">"):
                name = line[1:].split()[0]
                if name in records:
                    raise ValueError(f"Duplicate FASTA identifier in {path}: {name}")
                records[name] = []
            elif not name:
                raise ValueError(f"Sequence before FASTA header in {path}")
            else:
                records[name].append(line.upper())
    return {name: "".join(parts) for name, parts in records.items()}


def reverse_complement(sequence: str) -> str:
    return sequence.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def wrap(sequence: str, width: int = 80):
    for start in range(0, len(sequence), width):
        yield sequence[start:start + width]


def find_one(base: Path, patterns: list[str]) -> Path | None:
    for pattern in patterns:
        matches = sorted(base.glob(pattern))
        if matches:
            return matches[0]
    return None


def subset_hc_calls(source: Path, samples: set[str], destination: Path) -> int:
    count = 0
    with open_text(source) as inp, gzip.open(destination, "wt", encoding="utf-8", newline="") as out:
        reader = csv.DictReader(inp, delimiter="\t")
        if not reader.fieldnames or "sample_id" not in reader.fieldnames:
            raise ValueError(f"No sample_id column in {source}")
        writer = csv.DictWriter(out, fieldnames=reader.fieldnames, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in reader:
            if row.get("sample_id", "").strip() in samples:
                writer.writerow(row)
                count += 1
    return count


def make_fusion_list(source: Path, destination: Path) -> int:
    """Create the minimal FusionInspector input while retaining pair order."""
    seen: set[str] = set()
    names: list[str] = []
    with open_text(source) as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if not reader.fieldnames:
            raise ValueError(f"Empty fusion table: {source}")
        fusion_column = next((x for x in reader.fieldnames if x.lstrip("#") == "FusionName"), None)
        if fusion_column is None:
            raise ValueError(f"No #FusionName/FusionName column in {source}")
        for row in reader:
            name = row.get(fusion_column, "").strip()
            if name and "--" in name and name not in seen:
                seen.add(name)
                names.append(name)
    with destination.open("w", encoding="utf-8", newline="") as out:
        out.write("#FusionName\n")
        out.writelines(name + "\n" for name in names)
    return len(names)


def extract_ctat_sequences(target_fasta: Path, nr_gtf: Path, output_fasta: Path,
                           audit_path: Path) -> dict[str, int]:
    targets = read_fasta(target_fasta)
    models: dict[str, dict] = {}
    malformed = 0
    with open_text(nr_gtf) as handle:
        for line_number, raw in enumerate(handle, 1):
            if not raw.strip() or raw.startswith("#"):
                continue
            fields = raw.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] not in {"transcript", "exon"}:
                continue
            attrs = parse_attrs(fields[8])
            tid = attrs.get("transcript_id", "")
            if not tid:
                malformed += 1
                continue
            model = models.setdefault(tid, {
                "contig": fields[0], "strand": fields[6], "exons": [],
                "fusion_name": attrs.get("fusion_name", fields[0]),
                "left_breakpoint": attrs.get("left_breakpoint", ""),
                "right_breakpoint": attrs.get("right_breakpoint", ""),
            })
            if model["contig"] != fields[0] or model["strand"] != fields[6]:
                raise ValueError(f"Inconsistent model for {tid} at {nr_gtf}:{line_number}")
            if fields[2] == "exon":
                model["exons"].append((int(fields[3]), int(fields[4])))

    output_fasta.parent.mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    with gzip.open(output_fasta, "wt", encoding="utf-8") as fasta_out, \
            gzip.open(audit_path, "wt", encoding="utf-8", newline="") as audit_out:
        columns = ["nr_isoform_id", "fusion_name", "contig", "strand", "exon_count",
                   "sequence_length", "status", "reason", "left_breakpoint", "right_breakpoint"]
        writer = csv.DictWriter(audit_out, fieldnames=columns, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for tid, model in models.items():
            reason = ""
            contig_seq = targets.get(model["contig"])
            exons = sorted(set(model["exons"]))
            if contig_seq is None:
                reason = "CONTIG_NOT_IN_REBUILT_TARGET"
            elif not exons:
                reason = "NO_EXONS"
            elif any(start < 1 or end < start or end > len(contig_seq) for start, end in exons):
                reason = "EXON_OUTSIDE_REBUILT_TARGET"
            if reason:
                failed += 1
                sequence = ""
                status = "FAILED"
            else:
                sequence = "".join(contig_seq[start - 1:end] for start, end in exons)
                if model["strand"] == "-":
                    sequence = reverse_complement(sequence)
                status = "PASS"
                passed += 1
                header = (f"{tid}|fusion={model['fusion_name']}|source=REBUILT_CTAT_TARGET"
                          f"|left_breakpoint={model['left_breakpoint']}"
                          f"|right_breakpoint={model['right_breakpoint']}")
                fasta_out.write(">" + header + "\n")
                fasta_out.write("\n".join(wrap(sequence)) + "\n")
            writer.writerow({
                "nr_isoform_id": tid, "fusion_name": model["fusion_name"],
                "contig": model["contig"], "strand": model["strand"],
                "exon_count": len(exons), "sequence_length": len(sequence),
                "status": status, "reason": reason,
                "left_breakpoint": model["left_breakpoint"],
                "right_breakpoint": model["right_breakpoint"],
            })
    return {"models": len(models), "pass": passed, "failed": failed, "malformed_gtf_rows": malformed}


def choose_candidate_source(sample_dir: Path, sample: str) -> Path:
    intermediate = sample_dir / "CTAT_LR" / "fusion_intermediates_dir"
    exact = intermediate / (
        "chimeric_read_candidates.preliminary_candidates_info_from_chims_described."
        "read_support_filtered.wAnnot.annot_filter.pass.max_phase1_candidates"
    )
    if exact.is_file():
        return exact
    core = sample_dir / "core"
    candidate = find_one(core, [
        f"{sample}.ctat-LR-fusion.fusion_predictions.preliminary.tsv",
        "*fusion_predictions.preliminary.tsv",
    ])
    if candidate:
        return candidate
    candidate = find_one(sample_dir / "CTAT_LR", ["*fusion_predictions.preliminary.tsv"])
    if candidate:
        return candidate
    raise FileNotFoundError(f"No CTAT candidate fusion table for {sample}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", nargs=3, required=True, metavar=("SAMPLE1", "SAMPLE2", "SAMPLE3"))
    parser.add_argument("--metadata-root", type=Path, required=True)
    parser.add_argument("--hc-isoform-calls", type=Path, required=True)
    parser.add_argument("--reference-fasta", type=Path, required=True)
    parser.add_argument("--reference-index", type=Path, required=True)
    parser.add_argument("--annotation-gtf", type=Path, required=True,
                        help="Use the same GENCODE v44 GTF as the CTAT library")
    parser.add_argument("--ctat-genome-lib", type=Path, required=True,
                        help="CTAT ctat_genome_lib_build_dir containing ref_genome.fa/ref_annot.gtf")
    parser.add_argument("--ctat-mini-genome-script", type=Path, required=True,
                        help="FusionInspector/util/fusion_pair_to_mini_genome_join.pl")
    parser.add_argument("--step06-script", type=Path, required=True)
    parser.add_argument("--step07-script", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--minimap2", default="minimap2")
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--force", action="store_true", help="Delete and recreate only --output-dir")
    args = parser.parse_args()

    required = [args.metadata_root, args.hc_isoform_calls, args.reference_fasta,
                args.reference_index, args.annotation_gtf, args.ctat_genome_lib,
                args.ctat_mini_genome_script, args.step06_script, args.step07_script]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        parser.error("Missing required paths:\n" + "\n".join(missing))
    ctat_fasta = args.ctat_genome_lib / "ref_genome.fa"
    ctat_gtf = args.ctat_genome_lib / "ref_annot.gtf"
    for path in (ctat_fasta, ctat_gtf):
        if not path.is_file():
            parser.error(f"Missing CTAT reference file: {path}")
    if args.output_dir.exists() and any(args.output_dir.iterdir()):
        if not args.force:
            parser.error(f"Output is non-empty: {args.output_dir}; use --force only for this test directory")
        shutil.rmtree(args.output_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    logs = args.output_dir / "logs"
    logs.mkdir()

    samples = list(dict.fromkeys(args.samples))
    if len(samples) != 3:
        parser.error("Exactly three distinct sample IDs are required")
    missing_samples = [s for s in samples if not (args.metadata_root / s).is_dir()]
    if missing_samples:
        parser.error("Missing sample directories: " + ", ".join(missing_samples))

    sample_list = args.output_dir / "00_test_samples.tsv"
    with sample_list.open("w", encoding="utf-8", newline="") as out:
        out.write("sample_id\n" + "\n".join(samples) + "\n")
    hc_subset = args.output_dir / "01_test_high_confidence_isoform_sample_calls.tsv.gz"
    hc_count = subset_hc_calls(args.hc_isoform_calls, set(samples), hc_subset)
    if not hc_count:
        raise SystemExit("The selected samples have no step-01 HC isoform calls")

    ctat_root = args.output_dir / "ctat_native"
    per_sample: dict[str, dict] = {}
    for sample in samples:
        print(f"[{sample}] rebuilding CTAT mini-genome and extracting nr.gtf sequences", flush=True)
        sample_dir = args.metadata_root / sample
        core = sample_dir / "core"
        nr_gtf = find_one(core, [f"{sample}.fusion_isoforms.nr.gtf", "*fusion_isoforms.nr.gtf"])
        if nr_gtf is None:
            per_sample[sample] = {"status": "FAILED", "reason": "MISSING_NR_GTF"}
            continue
        sample_out = ctat_root / sample
        sample_out.mkdir(parents=True, exist_ok=True)
        candidate_source = choose_candidate_source(sample_dir, sample)
        fusion_list = sample_out / "candidate_fusion_pairs.tsv"
        fusion_pairs = make_fusion_list(candidate_source, fusion_list)
        if not fusion_pairs:
            per_sample[sample] = {"status": "FAILED", "reason": "NO_CANDIDATE_FUSION_PAIRS"}
            continue
        prefix = sample_out / "LR-FI_targets"
        command = [
            "perl", str(args.ctat_mini_genome_script), "--fusions", str(fusion_list),
            "--gtf", str(ctat_gtf), "--genome_fa", str(ctat_fasta),
            "--out_prefix", str(prefix), "--shrink_introns", "--max_intron_length", "1000",
        ]
        run(command, logs / f"{sample}.ctat_target.log")
        target_fasta = Path(str(prefix) + ".fa")
        target_gtf = Path(str(prefix) + ".gtf")
        if not target_fasta.is_file() or not target_gtf.is_file():
            raise RuntimeError(f"CTAT target builder did not publish FASTA/GTF for {sample}")
        stats = extract_ctat_sequences(
            target_fasta, nr_gtf,
            sample_out / f"{sample}.ctat_reference_nr_isoforms.fa.gz",
            sample_out / f"{sample}.ctat_reference_nr_isoforms.audit.tsv.gz",
        )
        per_sample[sample] = {
            "status": "PASS" if stats["failed"] == 0 else "PARTIAL",
            "candidate_source": str(candidate_source), "fusion_pairs": fusion_pairs,
            "nr_gtf": str(nr_gtf), **stats,
        }

    step06_out = args.output_dir / "step06_genome_projection"
    run([
        args.python, str(args.step06_script),
        "--metadata-root", str(args.metadata_root),
        "--sample-list", str(sample_list),
        "--hc-isoform-calls", str(hc_subset),
        "--reference-fasta", str(args.reference_fasta),
        "--reference-index", str(args.reference_index),
        "--output-dir", str(step06_out),
        "--minimap2", args.minimap2, "--threads", str(args.threads),
    ], logs / "step06.log")

    step07_out = args.output_dir / "step07_annotation_completion"
    run([
        args.python, str(args.step07_script),
        "--step06-audit", str(step06_out / "06_best_hc_isoform_reference_sequence_audit.tsv.gz"),
        "--reference-fasta", str(args.reference_fasta),
        "--annotation-gtf", str(args.annotation_gtf),
        "--output-dir", str(step07_out),
    ], logs / "step07.log")

    summary = {
        "purpose": "three_sample_sequence_method_comparison",
        "samples": samples, "step01_hc_sample_calls": hc_count,
        "ctat_native": per_sample,
        "step06_summary": str(step06_out / "06_summary.json"),
        "step07_summary": str(step07_out / "07_summary.json"),
        "interpretation": {
            "ctat_native": "nr.gtf sequence extracted from a rebuilt CTAT synthetic target",
            "step06": "read-supported observed span projected independently to GRCh38",
            "step07": "annotation-completed prediction based on accepted step-06 projection",
        },
    }
    (args.output_dir / "08_test_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
