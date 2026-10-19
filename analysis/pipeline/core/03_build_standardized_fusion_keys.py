#!/usr/bin/env python3
"""01. Rebuild standardised fusion keys using an isoform-anchored HC hierarchy.

Authoritative sample inclusion:
  analysis/result/00.sample_metadata/00_sample_metadata.tsv

This canonical table is generated from data/样本信息.xlsx by script 00.

Rows from samples absent from these two files are ignored before recurrence is
calculated. Tagged samples without calls are reported as pending and are not
treated as negative samples.

Primary-analysis artifact exclusion:
  HLA, mitochondrial, unresolved parent-pseudogene and upstream-unresolved
  homology calls are excluded. Ribosomal and resolved-pseudogene fusion RNAs
  remain eligible only through stricter isoform-level rescue rules. Strong
  promiscuous hotspots are learned from otherwise-HC isoform sample-calls and
  excluded when partner count is extreme, one gene-side breakpoint dominates,
  and the calls are concentrated in a single project.

Primary gene pair:
  direction-preserving left and right fusion partners; breakpoints ignored.
Primary breakpoint (formerly called event):
  fusion identity + genes + fusion breakpoints clustered by true genomic
  distance (both sides within 5 bp of a real observed representative).
Primary isoform:
  primary breakpoint + splice type + internal junction chains clustered by
  true coordinate distance. Mini-contig read-orientation signs are ignored;
  all overlapping junction coordinates must lie within 5 bp of a real
  observed representative. A shorter chain collapses only when it is a strict
  terminal prefix/suffix of that longer representative.

No coordinate is rounded, snapped to a fixed grid, averaged, or rewritten.
Breakpoint representatives maximize summed support. Isoform representatives
maximize observed junction-chain length first and summed support second, so a
short shared fragment cannot bridge distinct complete isoforms. Clusters are
representative-constrained rather than single-link.

High confidence is evaluated ONLY at the isoform level.  Every retained
breakpoint is the parent of at least one retained high-confidence isoform, and
every retained gene pair is obtained by collapsing those retained
breakpoints.  Broader-level aggregation is never used to rescue a weak
isoform.  Consequently the three main-analysis feature sets are strictly
nested: HC isoform -> parent breakpoint -> parent gene pair.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

TRUE = {"1", "TRUE", "T", "YES", "Y"}
BP_RE = re.compile(r"^([^:]+):(\d+):([^:]+)$")
COORD_RE = re.compile(r"(?<=:)(\d+)(?=(?:->|:))")
CHAIN_STRAND_RE = re.compile(r":[+-]/[+-](?=;|$)")
PSEUDOGENE_SYMBOL_RE = re.compile(r"P\d+$", re.IGNORECASE)
RIBOSOMAL_SYMBOL_RE = re.compile(r"^RP[LS]", re.IGNORECASE)
RPS6_KINASE_RE = re.compile(r"^RPS6K[AB]?\d", re.IGNORECASE)
HLA_SYMBOL_RE = re.compile(r"^HLA(?:-|$)", re.IGNORECASE)
MITO_CHROMS = {"M", "MT", "CHRM", "CHRMT"}

# Ensembl identifiers that remain in the CTAT/GENCODE reference used for this
# project but are no longer represented by an Ensembl ID in the current HGNC
# complete set.  ENSG00000196656 is AC004057.1/RPS26L1, annotated by Ensembl
# GRCh37 as a transcribed processed pseudogene of RPS26.
LEGACY_ENSEMBL_ARTIFACTS = {
    "ENSG00000196656": (True, True),
}


def clean(x):
    return str(x or "").strip()


def yes(x):
    return clean(x).upper() in TRUE


def number(x):
    try:
        return max(0, int(float(clean(x) or 0)))
    except ValueError:
        return 0


def support_reads(row):
    for field in ("support_read_count", "supporting_reads", "read_support", "num_reads"):
        if clean(row.get(field)):
            return number(row.get(field))
    return 0


def mapped_read_count(tag):
    """Return the alignment-report mapped-read denominator, or zero if absent."""
    return number(tag.get("mapped_reads"))


def apply_single_sample_ctat_style_filter(source, whitelist, out, args):
    """Apply reconstructable CTAT-like filters before cross-sample analysis.

    The retained NR table lacks CTAT's original LR_FFPM and BLAST results, so
    FFPM is reconstructed from NR support/mapped reads and sequence homology is
    handled by the existing paralog/pseudogene screen.
    """
    filtered = out / "01_single_sample_ctat_style_filtered_calls.tsv"
    sample_stats = defaultdict(Counter)
    abundance_rows, fieldnames = [], []
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fieldnames = list(reader.fieldnames or [])
        for row in reader:
            sample = clean(row.get("sample_id"))
            stats = sample_stats[sample]
            stats["input_rows"] += 1
            reads = support_reads(row)
            min_reads = (args.ctat_min_nonref_reads
                         if clean(row.get("splice_type")) == "INCL_NON_REF_SPLICE"
                         else args.ctat_min_ref_reads)
            if reads < min_reads:
                stats["excluded_read_support"] += 1
                continue
            mapped = mapped_read_count(whitelist.get(sample, {}))
            ffpm = reads * 1_000_000.0 / mapped if mapped else None
            if ffpm is None:
                stats["ffpm_not_evaluable_missing_mapped_reads"] += 1
                if args.ctat_require_ffpm:
                    stats["excluded_missing_ffpm_denominator"] += 1
                    continue
            elif ffpm < args.ctat_min_ffpm:
                stats["excluded_ffpm"] += 1
                continue
            stats["passed_abundance_rows"] += 1
            abundance_rows.append(row)

    pair_support = Counter()
    for row in abundance_rows:
        pair_support[(clean(row.get("sample_id")), gene_pair_key(row))] += support_reads(row)
    gene_pairs, gene_pair_support, pair_genes = defaultdict(set), Counter(), {}
    for (sample, pair), reads in pair_support.items():
        left, right = pair.split("|", 1) if "|" in pair else (pair, ".")
        pair_genes[(sample, pair)] = (left, right)
        for gene in (left, right):
            gene_pairs[(sample, gene)].add(pair)
            gene_pair_support[(sample, gene, pair)] = reads

    low_dominance_pairs = set()
    for (sample, gene), pairs in gene_pairs.items():
        if len(pairs) <= args.ctat_max_promiscuity:
            continue
        dominant = max(gene_pair_support[(sample, gene, pair)] for pair in pairs)
        cutoff = dominant * args.ctat_min_pct_dominant / 100.0
        low_dominance_pairs.update(
            (sample, pair) for pair in pairs
            if gene_pair_support[(sample, gene, pair)] < cutoff
        )
    surviving_gene_pairs = defaultdict(set)
    for sample_pair in pair_support:
        if sample_pair in low_dominance_pairs:
            continue
        sample, pair = sample_pair
        for gene in pair_genes[sample_pair]:
            surviving_gene_pairs[(sample, gene)].add(pair)
    still_promiscuous_genes = {
        key for key, pairs in surviving_gene_pairs.items()
        if len(pairs) > args.ctat_max_promiscuity
    }

    extra = ["single_sample_filter_status", "single_sample_reconstructed_ffpm"]
    output_fields = fieldnames + [x for x in extra if x not in fieldnames]
    with filtered.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=output_fields,
                                extrasaction="ignore")
        writer.writeheader()
        for row in abundance_rows:
            sample, pair = clean(row.get("sample_id")), gene_pair_key(row)
            left, right = pair_genes[(sample, pair)]
            stats = sample_stats[sample]
            if (sample, pair) in low_dominance_pairs:
                stats["excluded_low_pct_dominant_promiscuity"] += 1
                continue
            if ((sample, left) in still_promiscuous_genes or
                    (sample, right) in still_promiscuous_genes):
                stats["excluded_remaining_promiscuity"] += 1
                continue
            mapped = mapped_read_count(whitelist.get(sample, {}))
            row["single_sample_filter_status"] = "PASS"
            row["single_sample_reconstructed_ffpm"] = (
                f"{support_reads(row) * 1_000_000.0 / mapped:.6g}" if mapped else ""
            )
            writer.writerow(row)
            stats["retained_rows"] += 1

    audit_rows = []
    for sample in sorted(sample_stats):
        stats = sample_stats[sample]
        audit_rows.append({
            "sample_id": sample, "mapped_reads": mapped_read_count(whitelist.get(sample, {})) or "",
            **{field: stats[field] for field in (
                "input_rows", "excluded_read_support", "excluded_ffpm",
                "ffpm_not_evaluable_missing_mapped_reads", "excluded_missing_ffpm_denominator",
                "passed_abundance_rows", "excluded_low_pct_dominant_promiscuity",
                "excluded_remaining_promiscuity", "retained_rows")}
        })
    audit_fields = ["sample_id", "mapped_reads", "input_rows", "excluded_read_support",
                    "excluded_ffpm", "ffpm_not_evaluable_missing_mapped_reads",
                    "excluded_missing_ffpm_denominator", "passed_abundance_rows",
                    "excluded_low_pct_dominant_promiscuity",
                    "excluded_remaining_promiscuity", "retained_rows"]
    write_tsv(out / "01_single_sample_ctat_style_filter_audit.tsv", audit_rows, audit_fields)
    return filtered, sum(x["input_rows"] for x in sample_stats.values()), len(abundance_rows)


def parse_breakpoint(value):
    value = clean(value) or "."
    match = BP_RE.match(value)
    if not match:
        return None
    return match.group(1), int(match.group(2)), match.group(3)


def raw_breakpoint_signature(row):
    """Exact, unmodified breakpoint identity used as a clustering input."""
    left = parse_breakpoint(row.get("left_breakpoint"))
    right = parse_breakpoint(row.get("right_breakpoint"))
    prefix = (
        clean(row.get("fusion_name")) or ".",
        clean(row.get("left_gene")) or ".",
        clean(row.get("right_gene")) or ".",
    )
    if left is None or right is None:
        return prefix + (clean(row.get("left_breakpoint")) or ".",
                         clean(row.get("right_breakpoint")) or ".")
    return prefix + left + right


def exact_breakpoint_key(row):
    return "|".join((
        clean(row.get("fusion_name")) or ".",
        clean(row.get("left_gene")) or ".",
        clean(row.get("right_gene")) or ".",
        clean(row.get("left_breakpoint")) or ".",
        clean(row.get("right_breakpoint")) or ".",
    ))


def breakpoint_key(row, breakpoint_map):
    return breakpoint_map.get(raw_breakpoint_signature(row), exact_breakpoint_key(row))


def gene_pair_key(row):
    """Direction-preserving fusion partner pair, independent of breakpoints."""
    left = clean(row.get("left_gene")) or "."
    right = clean(row.get("right_gene")) or "."
    if left == "." and right == ".":
        return clean(row.get("fusion_name")) or "."
    return "|".join((left, right))


def raw_isoform_signature(row):
    return (raw_breakpoint_signature(row), clean(row.get("splice_type")) or ".",
            clean(row.get("internal_junction_chain")) or ".")


def isoform_key(row, isoform_map, breakpoint_map):
    signature = raw_isoform_signature(row)
    return isoform_map.get(signature, "|".join((
        breakpoint_key(row, breakpoint_map), signature[1], signature[2]
    )))


def isoform_key_strict(row):
    return "|".join(
        (
            clean(row.get("fusion_name")) or ".",
            clean(row.get("left_gene")) or ".",
            clean(row.get("right_gene")) or ".",
            clean(row.get("left_breakpoint")) or ".",
            clean(row.get("right_breakpoint")) or ".",
            clean(row.get("splice_type")) or ".",
            clean(row.get("internal_junction_chain")) or ".",
        )
    )


def global_isoform_structure(feature_id):
    """Decode the canonical representative embedded in a primary isoform key."""
    parts = clean(feature_id).split("|", 6)
    if len(parts) != 7:
        raise ValueError(f"Unexpected primary isoform feature_id: {feature_id}")
    fusion, left_gene, right_gene, left_bp, right_bp, splice_type, chain = parts
    return {
        "feature_id": feature_id,
        "breakpoint_id": "|".join(parts[:5]),
        "gene_pair_id": "|".join((left_gene, right_gene)),
        "fusion_name": fusion,
        "left_gene": left_gene,
        "right_gene": right_gene,
        "left_breakpoint": left_bp,
        "right_breakpoint": right_bp,
        "splice_type": splice_type,
        "internal_junction_chain": chain,
    }


def digest(value):
    return hashlib.blake2b(value.encode("utf-8"), digest_size=16).digest()


def find_hgnc(root, explicit=None):
    candidates = [Path(explicit)] if explicit else []
    candidates.extend([
        root / "analysis" / "reference" / "hgnc_complete_set.txt",
        root / "reference" / "hgnc_complete_set.txt",
        root / "hgnc_complete_set.txt",
    ])
    for path in candidates:
        if path.is_file():
            return path.resolve()
    return None


def find_ensembl_gtf(root, explicit=None):
    candidates = [Path(explicit)] if explicit else []
    candidates.extend([
        root / "analysis" / "reference" / "Homo_sapiens.GRCh38.115.gtf.gz",
        root / "reference" / "Homo_sapiens.GRCh38.115.gtf.gz",
    ])
    for path in candidates:
        if path.is_file():
            return path.resolve()
    return None


def load_hgnc(path):
    """Return gene name/alias/Ensembl ID -> artifact annotations.

    CTAT may emit an approved symbol, an alias, or a bare Ensembl gene ID.
    Indexing only HGNC symbols silently misses pseudogenes represented by an
    Ensembl ID, so all available identifiers must resolve to the same record.
    """
    annotations = dict(LEGACY_ENSEMBL_ARTIFACTS)
    if path is None:
        return annotations
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            symbol = clean(row.get("symbol")).upper()
            if not symbol:
                continue
            locus = " ".join((clean(row.get("locus_group")), clean(row.get("locus_type")))).lower()
            group = clean(row.get("gene_group")).lower()
            annotation = ("ribosomal protein" in group, "pseudogene" in locus)
            annotations[symbol] = annotation
            ensembl_id = clean(row.get("ensembl_gene_id")).upper().split(".", 1)[0]
            if ensembl_id:
                annotations[ensembl_id] = annotation
            # CTAT outputs can contain an approved symbol, a previous symbol, or
            # an alias.  Reuse the approved-symbol annotation for all HGNC names.
            for field in ("prev_symbol", "alias_symbol"):
                for alias in clean(row.get(field)).split("|"):
                    alias = alias.strip().upper()
                    if alias:
                        annotations.setdefault(alias, annotation)
    return annotations


def merge_annotation(annotations, key, annotation):
    key = clean(key).upper()
    if key.startswith("ENSG"):
        key = key.split(".", 1)[0]
    if not key:
        return
    old = annotations.get(key, (False, False))
    annotations[key] = (old[0] or annotation[0], old[1] or annotation[1])


def load_ensembl_gtf(path, annotations):
    """Add Ensembl gene IDs and GTF gene names/biotypes to annotations."""
    if path is None:
        raise SystemExit(
            "Ensembl GTF not found. Provide --gtf or install "
            "analysis/reference/Homo_sapiens.GRCh38.115.gtf.gz"
        )
    opener = gzip.open if str(path).lower().endswith(".gz") else open
    attribute_re = re.compile(r'(\S+) "([^"]*)";')
    with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("#"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) != 9 or fields[2] != "gene":
                continue
            attrs = dict(attribute_re.findall(fields[8]))
            gene_id = clean(attrs.get("gene_id")).split(".", 1)[0]
            gene_name = clean(attrs.get("gene_name"))
            biotype = clean(attrs.get("gene_biotype") or attrs.get("gene_type")).lower()
            upper_name = gene_name.upper()
            is_ribosomal = (bool(RIBOSOMAL_SYMBOL_RE.match(upper_name)) and
                             not bool(RPS6_KINASE_RE.match(upper_name)))
            is_pseudogene = "pseudogene" in biotype
            annotation = (is_ribosomal, is_pseudogene)
            merge_annotation(annotations, gene_id, annotation)
            merge_annotation(annotations, gene_name, annotation)
    return annotations


def partner_annotation(symbol, hgnc):
    """Classify a partner conservatively; avoid RPS6K kinase-family false hits."""
    raw = clean(symbol)
    # Strip a possible Ensembl version suffix (for example ENSG...56.6).
    key = raw.upper().split(".", 1)[0] if raw.upper().startswith("ENSG") else raw.upper()
    hgnc_ribosomal, hgnc_pseudogene = hgnc.get(key, (False, False))
    fallback_ribosomal = bool(RIBOSOMAL_SYMBOL_RE.match(key)) and not bool(RPS6_KINASE_RE.match(key))
    # Do not infer pseudogene status from a trailing P+digits pattern: it
    # falsely labels protein-coding symbols such as NUP133 and CEP83.
    fallback_pseudogene = False
    is_ribosomal = hgnc_ribosomal or fallback_ribosomal
    is_pseudogene = hgnc_pseudogene or fallback_pseudogene
    labels = []
    if is_ribosomal:
        labels.append("ribosomal_protein")
    if is_pseudogene:
        labels.append("pseudogene")
    return {
        "is_ribosomal": is_ribosomal,
        "is_pseudogene": is_pseudogene,
        "class": ";".join(labels) if labels else "other",
        "at_risk": is_ribosomal or is_pseudogene,
    }


def pair_artifact_annotation(row, hgnc):
    left = partner_annotation(row.get("left_gene"), hgnc)
    right = partner_annotation(row.get("right_gene"), hgnc)
    symbols = (clean(row.get("left_gene")), clean(row.get("right_gene")))
    breakpoints = (parse_breakpoint(row.get("left_breakpoint")),
                   parse_breakpoint(row.get("right_breakpoint")))
    reasons = []
    special_classes = []
    if left["is_ribosomal"] or right["is_ribosomal"]:
        special_classes.append("ribosomal_partner")
    if left["is_pseudogene"] or right["is_pseudogene"]:
        special_classes.append("pseudogene_partner")
        # A pseudogene-associated RNA is considered only when the upstream
        # homology screen could distinguish it from its parent gene.
        if (yes(row.get("parent_pseudogene_pair")) and
                not yes(row.get("parent_pseudogene_resolved"))):
            reasons.append("unresolved_parent_pseudogene_homology")
    if any(HLA_SYMBOL_RE.match(x) for x in symbols):
        reasons.append("HLA_partner")
        special_classes.append("HLA_partner")
    if any(bp and bp[0].upper() in MITO_CHROMS for bp in breakpoints):
        reasons.append("mitochondrial_breakpoint")
        special_classes.append("mitochondrial_partner")
    return left, right, reasons, sorted(set(special_classes))


def confidence_decision(row, sample, eh, ih, tag, isoform_support_by_sample,
                        event_support_by_sample, cohort_cells, cell_samples,
                        min_reads, singleton_min_reads, parent_min_reads, recurrent_min_reads,
                        recurrent_cells, technical_libraries, left_ann, right_ann,
                        retain_all_eligible=False, disable_general_recurrence_rescue=False):
    """Evaluate an isoform while preserving a strict isoform-anchored hierarchy."""
    reads = isoform_support_by_sample[(sample, ih)]
    parent_reads = event_support_by_sample[(sample, eh)]
    cohort = tag["cohort"]
    cells = cohort_cells[(cohort, ih)]
    libraries = cell_samples[(cohort, tag["cancer"], tag["cell_line"], ih)]
    biological_recurrence = len(cells) >= recurrent_cells
    technical_recurrence = len(libraries) >= technical_libraries
    exact_isoform_recurrent = biological_recurrence or technical_recurrence
    only_reference_splice = clean(row.get("splice_type")) == "ONLY_REF_SPLICE"
    has_ribosomal = left_ann["is_ribosomal"] or right_ann["is_ribosomal"]
    has_pseudogene = left_ann["is_pseudogene"] or right_ann["is_pseudogene"]
    reasons = []
    # Experimental mode: retain every isoform that already passed sample
    # admission, homology/artifact exclusion and structural clustering. This
    # deliberately bypasses all read-support and recurrence-based HC gates,
    # including the special ribosomal and resolved-pseudogene rescue rules.
    if retain_all_eligible:
        return True, ["retain_all_eligible_isoforms_experiment"]
    # Ribosomal-partner calls remain outside the core analysis unless they
    # pass a deliberately stringent, biologically independent rescue rule.
    if has_ribosomal:
        if reads >= 5 and only_reference_splice and len(cells) >= 2:
            reasons.append(
                "rescued_ribosomal_reference_isoform_reads_ge5_"
                "biological_cell_line_recurrence_ge2"
            )
        return bool(reasons), reasons

    # Resolved, transcribed pseudogene-associated RNAs are allowed, but do not
    # receive parent-breakpoint or technical-replicate rescue.
    if has_pseudogene:
        if (not exact_isoform_recurrent and reads >= singleton_min_reads and
                only_reference_splice):
            reasons.append(
                f"resolved_pseudogene_singleton_reference_isoform_reads_ge{singleton_min_reads}"
            )
        if reads >= recurrent_min_reads and biological_recurrence:
            reasons.append(
                f"resolved_pseudogene_biological_cell_line_recurrence_ge{recurrent_cells}"
                f"_with_sample_support_ge{recurrent_min_reads}"
            )
        return bool(reasons), reasons

    # Sensitivity mode: ordinary isoforms must stand on sample-local evidence.
    # Recurrence is still computed for auditing and for the stricter special
    # ribosomal/resolved-pseudogene rules above, but cannot rescue a 2-read
    # ordinary isoform.
    if disable_general_recurrence_rescue:
        if reads >= max(min_reads, singleton_min_reads):
            reasons.append(
                f"direct_isoform_read_support_ge{max(min_reads, singleton_min_reads)}_"
                "general_recurrence_rescue_disabled"
            )
        return bool(reasons), reasons

    # Parent-breakpoint support cannot rescue a weak singleton isoform. Exact
    # isoform recurrence and singleton evidence use separate read thresholds.
    if not exact_isoform_recurrent and reads >= max(min_reads, singleton_min_reads):
        reasons.append(
            f"singleton_direct_isoform_read_support_ge{max(min_reads, singleton_min_reads)}"
        )
    if reads >= recurrent_min_reads and biological_recurrence:
        reasons.append(
            f"biological_same_cohort_cell_line_recurrence_ge{recurrent_cells}"
            f"_with_sample_support_ge{recurrent_min_reads}"
        )
    if reads >= recurrent_min_reads and technical_recurrence:
        reasons.append(
            f"technical_same_cell_line_library_recurrence_ge{technical_libraries}"
            f"_with_sample_support_ge{recurrent_min_reads}"
        )
    return bool(reasons), reasons


def project_root(argument):
    candidates = [Path(argument)] if argument else []
    here = Path(__file__).resolve()
    candidates.extend([here.parents[3], Path.cwd()])
    for candidate in candidates:
        if (candidate / "data" / "样本信息.xlsx").is_file():
            return candidate.resolve()
    raise SystemExit("Cannot locate Fusion_longread project root; pass it as argument 1")


def load_whitelist(root, sample_metadata=None):
    path = (Path(sample_metadata).resolve() if sample_metadata else
            root / "analysis" / "result" / "00.sample_metadata" / "00_sample_metadata.tsv")
    if not path.is_file():
        raise SystemExit(f"Missing canonical sample metadata: {path}\nRun script 00 first.")
    whitelist = {}
    duplicates = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for line_no, row in enumerate(csv.DictReader(handle, delimiter="\t"), 2):
            sample = clean(row.get("sample_id")); cohort = clean(row.get("cohort")).capitalize()
            if not sample: continue
            if cohort not in {"Cancer", "Normal"}: raise SystemExit(f"Invalid cohort/tag for {sample}: {cohort!r}")
            record = {"sample_id": sample, "cohort": cohort,
                      "cell_line": clean(row.get("cell_line")) or "Unspecified",
                      "cancer": clean(row.get("cancer")) or "Unspecified",
                      "project": clean(row.get("project")) or "Unspecified",
                      "platform": clean(row.get("platform")) or "Unspecified",
                      "mapped_reads": clean(row.get("mapped_reads")), "mapping_rate": clean(row.get("mapping_rate")),
                      "alignment_report_found": clean(row.get("alignment_report_found")),
                      "tag_file": str(path), "tag_line": line_no}
            if sample in whitelist: duplicates.append((sample, whitelist[sample], record))
            else: whitelist[sample] = record
    if duplicates:
        names = ", ".join(x[0] for x in duplicates[:10])
        raise SystemExit(f"Duplicate sample IDs in tag files (first 10): {names}")
    return whitelist


def write_tsv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_paralog_clusters(path):
    gene_clusters = defaultdict(set)
    if not path or not path.is_file():
        return gene_clusters
    with path.open(encoding="utf-8-sig") as handle:
        for cluster_id, line in enumerate(handle, 1):
            genes = {clean(x).upper() for x in line.rstrip("\r\n").split("\t") if clean(x)}
            for gene in genes:
                gene_clusters[gene].add(cluster_id)
    return gene_clusters


def parent_pseudogene_root(symbol):
    value = clean(symbol).upper()
    for pattern in (r"^((?:RPL|RPS)\d+[A-Z]?)P\d+$",
                    r"^((?:MRPL|MRPS)\d+[A-Z]?)P\d+$",
                    r"^([A-Z][A-Z0-9-]*[A-Z0-9])P\d+$"):
        match = re.match(pattern, value)
        if match:
            return match.group(1)
    return ""


def load_preliminary_local_breakpoints(nr_metadata_path):
    """Index CTAT mini-reference anchors next to one NR metadata file.

    Representative-read membership is the strongest link.  Event-level
    fallback is accepted only when all matching preliminary rows encode the
    same pair of local anchors.
    """
    core = nr_metadata_path.parent
    candidates = sorted(core.glob("*.ctat-LR-fusion.fusion_predictions.preliminary.tsv"))
    if not candidates:
        candidates = sorted(core.glob("*preliminary.tsv"))
    if not candidates:
        return {}, {}
    by_read = defaultdict(list)
    by_event = defaultdict(list)
    with candidates[0].open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            fusion = clean(row.get("#FusionName") or row.get("FusionName") or row.get("fusion_name"))
            key = (fusion, clean(row.get("LeftBreakpoint")), clean(row.get("RightBreakpoint")))
            anchors = (clean(row.get("LeftLocalBreakpoint")),
                       clean(row.get("RightLocalBreakpoint")))
            if not fusion or not all(anchors):
                continue
            by_event[key].append(anchors)
            for read_id in clean(row.get("LR_accessions")).split(","):
                if clean(read_id):
                    by_read[(key, clean(read_id))].append(anchors)
    return by_read, by_event


def resolve_local_breakpoints(row, by_read, by_event):
    existing = (clean(row.get("left_local_breakpoint")),
                clean(row.get("right_local_breakpoint")))
    if all(existing):
        return existing[0], existing[1], "NR_METADATA"
    key = (clean(row.get("fusion_name")), clean(row.get("left_breakpoint")),
           clean(row.get("right_breakpoint")))
    read_key = (key, clean(row.get("representative_read_id")))
    read_signatures = set(by_read.get(read_key, [])) if read_key[1] else set()
    if len(read_signatures) == 1:
        left, right = next(iter(read_signatures))
        return left, right, "REPRESENTATIVE_READ_PRELIMINARY"
    event_signatures = set(by_event.get(key, []))
    if len(event_signatures) == 1:
        left, right = next(iter(event_signatures))
        return left, right, "UNIQUE_EVENT_PRELIMINARY"
    if read_signatures or event_signatures:
        return "", "", "AMBIGUOUS_PRELIMINARY_LOCAL_BREAKPOINTS"
    return "", "", "NO_PRELIMINARY_LOCAL_BREAKPOINT"


def build_source_from_nr_metadata(root, whitelist, out, paralog_path, metadata_roots=None):
    """Create the complete Cancer+Normal source table directly from per-sample NR metadata."""
    output = out / "01_combined_raw_nr_calls.tsv"
    paralogs = load_paralog_clusters(paralog_path)
    base_fields = [
        "cohort", "sample_id", "cell_line", "cancer", "project", "platform", "nr_isoform_id", "fusion_name",
        "left_gene", "right_gene", "gene_pair", "gene_pair_unordered", "left_breakpoint",
        "right_breakpoint", "splice_type", "exon_block_count", "support_read_count",
        "same_paralog_cluster", "paralog_cluster_ids", "paralog_resolved",
        "paralog_filter_status", "parent_pseudogene_pair", "same_parent_symbol_root",
        "pseudogene_parent_root", "parent_pseudogene_resolved", "homology_filter_status",
        "include_main_analysis", "internal_junction_chain", "representative_block_chain",
        "left_local_breakpoint", "right_local_breakpoint", "local_breakpoint_source"
    ]
    extra_fields = []
    found = set()
    file_rows = []
    folders = ([Path(x).resolve() for x in metadata_roots] if metadata_roots
               else [root / "data" / "metadata"])
    candidates = {}
    suffix = ".fusion_isoforms.nr_metadata.tsv"
    for folder in folders:
        if not folder.is_dir():
            raise SystemExit(f"NR metadata search root not found: {folder}")
        for path in folder.rglob(f"*{suffix}"):
            sample = path.name[:-len(suffix)]
            if sample not in whitelist:
                continue
            rank = (len(path.relative_to(folder).parts), str(path).lower())
            if sample not in candidates or rank < candidates[sample][0]:
                candidates[sample] = (rank, path)
    for sample in sorted(candidates):
            path = candidates[sample][1]
            suffix = ".fusion_isoforms.nr_metadata.tsv"
            sample = path.name[:-len(suffix)] if path.name.endswith(suffix) else path.parent.parent.name
            tag = whitelist.get(sample)
            if not tag:
                continue
            found.add(sample)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            file_rows.append((path, sample, tag, rows))
            for field in (rows[0].keys() if rows else []):
                if field not in base_fields and field not in extra_fields:
                    extra_fields.append(field)
    fields = base_fields + extra_fields
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for path, sample, tag, rows in file_rows:
            preliminary_by_read, preliminary_by_event = load_preliminary_local_breakpoints(path)
            for original in rows:
                row = dict(original)
                local_left, local_right, local_source = resolve_local_breakpoints(
                    row, preliminary_by_read, preliminary_by_event)
                left, right = clean(row.get("left_gene")), clean(row.get("right_gene"))
                pair = f"{left}::{right}"
                shared = sorted(paralogs.get(left.upper(), set()) & paralogs.get(right.upper(), set()))
                left_root, right_root = parent_pseudogene_root(left), parent_pseudogene_root(right)
                direct_parent = (left_root and left_root == right.upper()) or (right_root and right_root == left.upper())
                same_root = bool(left_root and right_root and left_root == right_root)
                unresolved = bool(shared or direct_parent or same_root)
                row.update({
                    "cohort": tag["cohort"], "sample_id": sample,
                    "cell_line": tag["cell_line"], "cancer": tag["cancer"],
                    "project": tag["project"], "platform": tag["platform"],
                    "gene_pair": pair, "gene_pair_unordered": "::".join(sorted((left, right))),
                    "left_local_breakpoint": local_left,
                    "right_local_breakpoint": local_right,
                    "local_breakpoint_source": local_source,
                    "same_paralog_cluster": str(bool(shared)).upper(),
                    "paralog_cluster_ids": ",".join(map(str, shared)),
                    "paralog_resolved": "FALSE",
                    "paralog_filter_status": "unresolved_exclude" if shared else "not_paralog_include",
                    "parent_pseudogene_pair": str(bool(direct_parent)).upper(),
                    "same_parent_symbol_root": str(same_root).upper(),
                    "pseudogene_parent_root": left_root if left_root else right_root,
                    "parent_pseudogene_resolved": "FALSE",
                    "homology_filter_status": "unresolved_homology_exclude" if unresolved else "no_homology_flag_include",
                    "include_main_analysis": str(not unresolved).upper(),
                })
                writer.writerow(row)
    missing = sorted(set(whitelist) - found)
    write_tsv(out / "01_nr_metadata_discovery.tsv",
              [{"sample_id": s, "cohort": whitelist[s]["cohort"],
                "nr_metadata_found": str(s in found).upper(),
                "status": "available" if s in found else "pending_no_nr_metadata"}
               for s in sorted(whitelist)],
              ["sample_id", "cohort", "nr_metadata_found", "status"])
    return output, found, missing


def chain_coordinates(chain):
    return tuple(int(x) for x in COORD_RE.findall(chain))


def chain_skeleton(chain):
    """Coordinate-free chain representation with redundant read orientation removed."""
    return CHAIN_STRAND_RE.sub(":*/*", COORD_RE.sub("{coord}", chain))


def chain_junctions(chain):
    """Return ((orientation-normalised segment skeleton, left, right), ...).

    Breakpoint identity already contains genomic strand, so the +/- pair on a
    FusionInspector mini-contig is not allowed to create a second isoform.
    Malformed chains return an empty tuple and are kept as exact identities.
    """
    if clean(chain) in {"", "."}:
        return ()
    junctions = []
    for segment in chain.split(";"):
        coords = tuple(int(x) for x in COORD_RE.findall(segment))
        if len(coords) != 2:
            return ()
        junctions.append((chain_skeleton(segment), coords[0], coords[1]))
    return tuple(junctions)


def chain_match_to_representative(representative, candidate, tolerance):
    """Match equal chains or a strict terminal prefix/suffix to a longer seed.

    The representative is selected longest-first. This is essential: a short
    common fragment must not merge two incompatible full-length isoforms.
    Returns (relation, maximum coordinate offset, matched junction count), or
    None when the candidate is structurally distinct.
    """
    rep = chain_junctions(representative)
    cand = chain_junctions(candidate)
    if not rep or not cand:
        return ("exact_unparsed_chain", 0, 0) if representative == candidate else None
    if len(cand) > len(rep):
        return None
    starts = [0] if len(cand) == len(rep) else [0, len(rep) - len(cand)]
    for start in dict.fromkeys(starts):
        window = rep[start:start + len(cand)]
        if any(a[0] != b[0] for a, b in zip(window, cand)):
            continue
        offsets = [abs(a - b)
                   for r, c in zip(window, cand)
                   for a, b in ((r[1], c[1]), (r[2], c[2]))]
        if all(x <= tolerance for x in offsets):
            relation = ("equal_junction_chain" if len(cand) == len(rep) else
                        "terminal_prefix_subset" if start == 0 else
                        "terminal_suffix_subset")
            return relation, max(offsets, default=0), len(cand)
    return None


def build_distance_cluster_maps(source, whitelist, hgnc, tolerance, out):
    """Build deterministic, true-distance breakpoint and isoform maps.

    Representatives are exact observed variants. Breakpoints use the
    highest-support unassigned variant. Isoforms use the longest observed
    internal chain first, then highest support, so a short terminal fragment
    cannot bridge two distinct full-length isoforms. Assignment is always
    measured directly to the representative; transitive chaining is forbidden.
    """
    bp_support = Counter()
    iso_support = Counter()
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row_no, row in enumerate(csv.DictReader(handle, delimiter="\t"), 1):
            sample = clean(row.get("sample_id"))
            if sample not in whitelist:
                continue
            _, _, artifact_reasons, _ = pair_artifact_annotation(row, hgnc)
            if artifact_reasons or not yes(row.get("include_main_analysis")):
                continue
            reads = max(1, support_reads(row))
            bp_sig = raw_breakpoint_signature(row)
            iso_sig = raw_isoform_signature(row)
            bp_support[bp_sig] += reads
            iso_support[iso_sig] += reads
            if row_no % 250000 == 0:
                print(f"Coordinate clustering pre-pass: {row_no:,} source rows", flush=True)

    # Valid parsed signatures contain 3 identity fields + 3 left-BP fields +
    # 3 right-BP fields. Invalid coordinates remain exact singleton variants.
    bp_groups = defaultdict(list)
    bp_map = {}
    bp_audit = []
    for sig, weight in bp_support.items():
        if len(sig) != 9 or not isinstance(sig[4], int) or not isinstance(sig[7], int):
            key = "|".join(map(str, sig[:3] + sig[3:]))
            bp_map[sig] = key
            bp_audit.append({"fusion_name": sig[0], "left_gene": sig[1], "right_gene": sig[2],
                             "raw_left_breakpoint": sig[3], "raw_right_breakpoint": sig[4],
                             "representative_left_breakpoint": sig[3],
                             "representative_right_breakpoint": sig[4],
                             "left_offset_bp": 0, "right_offset_bp": 0,
                             "summed_support_reads": weight, "breakpoint_key_primary": key,
                             "cluster_method": "invalid_coordinate_exact_identity"})
            continue
        group = (sig[0], sig[1], sig[2], sig[3], sig[5], sig[6], sig[8])
        bp_groups[group].append(sig)

    for group in sorted(bp_groups):
        remaining = set(bp_groups[group])
        ordered = sorted(remaining, key=lambda x: (-bp_support[x], x[4], x[7]))
        while remaining:
            seed = next(x for x in ordered if x in remaining)
            members = [x for x in remaining
                       if abs(x[4] - seed[4]) <= tolerance and abs(x[7] - seed[7]) <= tolerance]
            rep_left = f"{seed[3]}:{seed[4]}:{seed[5]}"
            rep_right = f"{seed[6]}:{seed[7]}:{seed[8]}"
            key = "|".join((seed[0], seed[1], seed[2], rep_left, rep_right))
            for sig in sorted(members, key=lambda x: (x[4], x[7])):
                bp_map[sig] = key
                bp_audit.append({
                    "fusion_name": sig[0], "left_gene": sig[1], "right_gene": sig[2],
                    "raw_left_breakpoint": f"{sig[3]}:{sig[4]}:{sig[5]}",
                    "raw_right_breakpoint": f"{sig[6]}:{sig[7]}:{sig[8]}",
                    "representative_left_breakpoint": rep_left,
                    "representative_right_breakpoint": rep_right,
                    "left_offset_bp": sig[4] - seed[4], "right_offset_bp": sig[7] - seed[7],
                    "summed_support_reads": bp_support[sig], "breakpoint_key_primary": key,
                    "cluster_method": f"representative_coordinate_distance_le_{tolerance}bp",
                })
            remaining.difference_update(members)

    # Internal-chain clustering is performed only after breakpoint assignment.
    # Genomic breakpoint strand is authoritative, so mini-contig +/- notation
    # is ignored. A shorter chain may collapse only when it is a coordinate-
    # compatible terminal prefix/suffix of a longer representative.
    iso_groups = defaultdict(list)
    for sig in iso_support:
        bp_sig, splice_type, chain = sig
        iso_groups[(bp_map[bp_sig], splice_type)].append(sig)

    iso_map = {}
    iso_audit = []
    for group in sorted(iso_groups):
        remaining = set(iso_groups[group])
        ordered = sorted(remaining, key=lambda x: (
            -len(chain_junctions(x[2])), -iso_support[x], chain_skeleton(x[2]), x[2]
        ))
        while remaining:
            seed = next(x for x in ordered if x in remaining)
            members = {}
            for sig in remaining:
                match = chain_match_to_representative(seed[2], sig[2], tolerance)
                if match is not None:
                    members[sig] = match
            primary = "|".join((group[0], group[1], seed[2]))
            for sig in sorted(members, key=lambda x: x[2]):
                relation, max_offset, matched_n = members[sig]
                iso_map[sig] = primary
                iso_audit.append({
                    "breakpoint_key_primary": group[0], "splice_type": group[1],
                    "raw_internal_junction_chain": sig[2],
                    "representative_internal_junction_chain": seed[2],
                    "max_absolute_offset_bp": max_offset,
                    "matched_junction_count": matched_n,
                    "representative_junction_count": len(chain_junctions(seed[2])),
                    "terminal_subset_collapsed": str(relation.startswith("terminal_")).upper(),
                    "mini_contig_strand_ignored": "TRUE",
                    "summed_support_reads": iso_support[sig], "isoform_key_primary": primary,
                    "cluster_method": f"{relation}_representative_distance_le_{tolerance}bp",
                })
            remaining.difference_update(members.keys())

    write_tsv(out / "01_breakpoint_coordinate_cluster_map.tsv", bp_audit,
              ["fusion_name", "left_gene", "right_gene", "raw_left_breakpoint",
               "raw_right_breakpoint", "representative_left_breakpoint",
               "representative_right_breakpoint", "left_offset_bp", "right_offset_bp",
               "summed_support_reads", "breakpoint_key_primary", "cluster_method"])
    write_tsv(out / "01_isoform_internal_chain_cluster_map.tsv", iso_audit,
              ["breakpoint_key_primary", "splice_type", "raw_internal_junction_chain",
               "representative_internal_junction_chain", "max_absolute_offset_bp",
               "matched_junction_count", "representative_junction_count",
               "terminal_subset_collapsed", "mini_contig_strand_ignored",
               "summed_support_reads", "isoform_key_primary", "cluster_method"])
    return bp_map, iso_map


def identify_promiscuous_hotspots(source, whitelist, hgnc, breakpoint_map,
                                  isoform_map, isoform_sample_support,
                                  event_sample_support, isoform_cohort_cells,
                                  isoform_cell_samples, args, out):
    """Identify gene-side fusion hubs among otherwise HC isoform sample-calls.

    Observations are de-duplicated by sample and primary isoform.  A strong
    hotspot either combines extreme partner count with concentrated breakpoint
    and project evidence, or falls in the extreme partner-count tail with high
    normalized partner entropy. Moderate hotspots are audited but not removed.
    """
    genes = defaultdict(lambda: {
        "partners": set(), "samples": set(), "cell_lines": set(),
        "cancer_types": set(), "projects": defaultdict(set), "partners_n": Counter(),
        "positions": Counter(), "sample_calls": 0, "support_reads": 0,
    })
    seen = set()
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row_no, row in enumerate(csv.DictReader(handle, delimiter="\t"), 1):
            sample = clean(row.get("sample_id"))
            left_ann, right_ann, artifact_reasons, _ = pair_artifact_annotation(row, hgnc)
            if sample not in whitelist or artifact_reasons or not yes(row.get("include_main_analysis")):
                continue
            ep = breakpoint_key(row, breakpoint_map)
            ip = isoform_key(row, isoform_map, breakpoint_map)
            eh, ih = digest(ep), digest(ip)
            isoform_hc, _ = confidence_decision(
                row, sample, eh, ih, whitelist[sample], isoform_sample_support,
                event_sample_support, isoform_cohort_cells, isoform_cell_samples,
                args.min_isoform_reads, args.singleton_min_reads, args.parent_min_reads,
                args.recurrent_min_reads, args.recurrent_cell_lines,
                args.technical_libraries, left_ann, right_ann,
                args.retain_all_eligible_isoforms,
                args.disable_general_recurrence_rescue
            )
            if not isoform_hc:
                continue
            observation = (sample, ip)
            if observation in seen:
                continue
            seen.add(observation)
            tag = whitelist[sample]
            left_gene, right_gene = clean(row.get("left_gene")), clean(row.get("right_gene"))
            ep_parts = ep.split("|")
            representative_bps = ((ep_parts[-2], ep_parts[-1]) if len(ep_parts) >= 5
                                  else (clean(row.get("left_breakpoint")),
                                        clean(row.get("right_breakpoint"))))
            for side, gene, partner, bp_value in (
                    ("left", left_gene, right_gene, representative_bps[0]),
                    ("right", right_gene, left_gene, representative_bps[1])):
                if not gene or gene == ".":
                    continue
                x = genes[gene]
                x["partners"].add(partner or ".")
                x["samples"].add(sample)
                x["cell_lines"].add((tag["cohort"], tag["cancer"], tag["cell_line"]))
                x["cancer_types"].add(tag["cancer"])
                x["projects"][tag["project"]].add(sample)
                x["partners_n"][partner or "."] += 1
                parsed = parse_breakpoint(bp_value)
                position_key = (side, parsed[0], parsed[1], parsed[2]) if parsed else (side, clean(bp_value))
                x["positions"][position_key] += 1
                x["sample_calls"] += 1
                x["support_reads"] += isoform_sample_support[(sample, ih)]
            if row_no % 250000 == 0:
                print(f"Hotspot pre-pass: {row_no:,} source rows", flush=True)

    partner_counts = sorted(len(x["partners"]) for x in genes.values())
    if partner_counts:
        p99_index = max(0, math.ceil(0.99 * len(partner_counts)) - 1)
        partner_p99 = partner_counts[p99_index]
    else:
        partner_p99 = 0
    strong_partner_cutoff = max(args.hotspot_min_partners, partner_p99)
    moderate_partner_cutoff = max(args.hotspot_moderate_min_partners, partner_p99)
    if partner_counts:
        extreme_index = max(0, math.ceil(args.hotspot_extreme_quantile * len(partner_counts)) - 1)
        extreme_partner_cutoff = max(args.hotspot_min_partners, partner_counts[extreme_index])
    else:
        extreme_partner_cutoff = 0
    audit_rows, strong_genes = [], set()
    for gene, x in sorted(genes.items()):
        n = x["sample_calls"]
        partner_n = len(x["partners"])
        max_partner_count = max(x["partners_n"].values(), default=0)
        max_partner = min((p for p, c in x["partners_n"].items() if c == max_partner_count), default="")
        max_partner_fraction = max_partner_count / n if n else 0
        probs = [c / n for c in x["partners_n"].values()] if n else []
        entropy = -sum(p * math.log(p) for p in probs if p > 0)
        normalized_entropy = entropy / math.log(partner_n) if partner_n > 1 else 0
        max_bp_count = max(x["positions"].values(), default=0)
        bp_fraction = max_bp_count / n if n else 0
        dominant_project_count = max((len(v) for v in x["projects"].values()), default=0)
        dominant_project = min((p for p, v in x["projects"].items()
                                if len(v) == dominant_project_count), default="")
        project_fraction = dominant_project_count / len(x["samples"]) if x["samples"] else 0
        concentrated_hotspot = (partner_n >= strong_partner_cutoff and
                                bp_fraction >= args.hotspot_breakpoint_fraction and
                                project_fraction >= args.hotspot_project_fraction and
                                len(x["projects"]) <= args.hotspot_max_projects)
        extreme_partner_hotspot = (partner_n >= extreme_partner_cutoff and
                                   normalized_entropy >= args.hotspot_extreme_min_entropy)
        strong = concentrated_hotspot or extreme_partner_hotspot
        evidence = sum((bp_fraction >= 0.50,
                        project_fraction >= args.hotspot_project_fraction,
                        normalized_entropy >= 0.70,
                        max_partner_fraction < 0.30))
        moderate = (not strong and partner_n >= moderate_partner_cutoff and evidence >= 2)
        level = "strong_hotspot" if strong else "moderate_hotspot" if moderate else "not_hotspot"
        if strong:
            strong_genes.add(gene)
        audit_rows.append({
            "gene": gene, "sample_call_count": n, "support_read_sum": x["support_reads"],
            "positive_sample_count": len(x["samples"]), "cell_line_count": len(x["cell_lines"]),
            "cancer_type_count": len(x["cancer_types"]), "partner_count": partner_n,
            "partner_count_p99": partner_p99, "strong_partner_cutoff": strong_partner_cutoff,
            "extreme_partner_cutoff": extreme_partner_cutoff,
            "breakpoint_count": len(x["positions"]),
            "largest_breakpoint_count": max_bp_count,
            "breakpoint_cluster_fraction": f"{bp_fraction:.6g}",
            "project_count": len(x["projects"]), "dominant_project": dominant_project,
            "project_concentration": f"{project_fraction:.6g}",
            "max_partner": max_partner, "max_partner_fraction": f"{max_partner_fraction:.6g}",
            "partner_entropy": f"{entropy:.6g}",
            "normalized_partner_entropy": f"{normalized_entropy:.6g}",
            "hotspot_level": level,
            "exclude_from_primary": str(strong).upper(),
            "exclusion_reason": ("extreme_promiscuous_hotspot_high_partner_entropy"
                                 if extreme_partner_hotspot else
                                 "promiscuous_hotspot_many_partners_same_breakpoint_single_project"
                                 if concentrated_hotspot else ""),
        })
    fields = ["gene", "sample_call_count", "support_read_sum", "positive_sample_count",
              "cell_line_count", "cancer_type_count", "partner_count", "partner_count_p99",
              "strong_partner_cutoff", "extreme_partner_cutoff", "breakpoint_count", "largest_breakpoint_count",
              "breakpoint_cluster_fraction", "project_count", "dominant_project",
              "project_concentration", "max_partner", "max_partner_fraction",
              "partner_entropy", "normalized_partner_entropy", "hotspot_level",
              "exclude_from_primary", "exclusion_reason"]
    write_tsv(out / "01_promiscuous_hotspot_gene_audit.tsv", audit_rows, fields)
    write_tsv(out / "01_promiscuous_hotspot_genes_excluded.tsv",
              [x for x in audit_rows if x["exclude_from_primary"] == "TRUE"], fields)
    return strong_genes, partner_p99, strong_partner_cutoff


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", nargs="?")
    parser.add_argument("output_dir", nargs="?")
    parser.add_argument("--source-calls", help="Optional prebuilt all-calls TSV. By default, build directly from per-sample NR metadata files")
    parser.add_argument("--sample-metadata", help="Sample metadata TSV; defaults to the canonical Step 00 output")
    parser.add_argument("--nr-metadata-root", action="append", default=[],
                        help="Root to search recursively for per-sample NR metadata; repeat as needed")
    parser.add_argument("--paralog-clusters", help="STAR_FUSION_paralog_clusters.dat; defaults to project root")
    parser.add_argument("--hgnc", help="HGNC complete-set TSV; defaults to analysis/reference/hgnc_complete_set.txt")
    parser.add_argument("--gtf", help="Ensembl GRCh38 GTF(.gz) used to classify bare ENSG pseudogenes")
    parser.add_argument("--coordinate-tolerance", type=int, default=5,
                        help="Maximum true coordinate distance to an observed representative (default: 5 bp)")
    parser.add_argument("--min-isoform-reads", type=int, default=3,
                        help="Legacy direct-evidence floor (default: 3); the stricter singleton threshold also applies")
    parser.add_argument("--singleton-min-reads", type=int, default=5,
                        help="Reads required when an exact isoform lacks biological or technical recurrence (default: 5)")
    parser.add_argument("--parent-min-reads", type=int, default=3,
                        help="Parent breakpoint reads required to anchor a 2-read reference isoform (default: 3)")
    parser.add_argument("--recurrent-min-reads", type=int, default=2,
                        help="Minimum local reads when recurrence is used (default: 2; never rescue a singleton)")
    parser.add_argument("--recurrent-cell-lines", type=int, default=2,
                        help="Independent same-cohort cell-line identities required for recurrence (default: 2)")
    parser.add_argument("--technical-libraries", type=int, default=2,
                        help="Same-cell-line libraries required for technical recurrence (default: 2)")
    parser.add_argument("--retain-all-eligible-isoforms", action="store_true",
                        help="EXPERIMENTAL: bypass all isoform read-support/recurrence HC gates after pre-filtering")
    parser.add_argument("--disable-general-recurrence-rescue", action="store_true",
                        help="EXPERIMENTAL: ordinary isoforms require the direct/singleton read threshold; recurrence remains available only to special ribosomal/resolved-pseudogene rules")
    parser.add_argument("--no-single-sample-ctat-filter", action="store_true",
                        help="Disable the default CTAT-style pre-filter")
    parser.add_argument("--ctat-min-ref-reads", type=int, default=1,
                        help="Minimum reads for ONLY_REF_SPLICE (default: 1)")
    parser.add_argument("--ctat-min-nonref-reads", type=int, default=2,
                        help="Minimum reads for INCL_NON_REF_SPLICE (default: 2)")
    parser.add_argument("--ctat-min-ffpm", type=float, default=0.1,
                        help="Minimum reconstructed support reads per million mapped reads (default: 0.1)")
    parser.add_argument("--ctat-require-ffpm", action="store_true",
                        help="Exclude calls lacking a mapped-read denominator")
    parser.add_argument("--ctat-max-promiscuity", type=int, default=10,
                        help="Maximum sample-local partners per gene (default: 10)")
    parser.add_argument("--ctat-min-pct-dominant", type=float, default=20.0,
                        help="Minimum percent of dominant partner support (default: 20)")
    parser.add_argument("--hotspot-min-partners", type=int, default=20,
                        help="Minimum partners for strong promiscuous-hotspot testing (default: 20)")
    parser.add_argument("--hotspot-moderate-min-partners", type=int, default=10,
                        help="Minimum partners for moderate hotspot annotation (default: 10)")
    parser.add_argument("--hotspot-breakpoint-fraction", type=float, default=0.80,
                        help="Strong-hotspot minimum dominant gene-side breakpoint fraction (default: 0.80)")
    parser.add_argument("--hotspot-project-fraction", type=float, default=0.80,
                        help="Strong-hotspot minimum dominant-project fraction (default: 0.80)")
    parser.add_argument("--hotspot-max-projects", type=int, default=1,
                        help="Maximum distinct projects for strong hotspot status (default: 1)")
    parser.add_argument("--hotspot-extreme-quantile", type=float, default=0.999,
                        help="Partner-count quantile for project-independent extreme-hotspot exclusion (default: 0.999)")
    parser.add_argument("--hotspot-extreme-min-entropy", type=float, default=0.80,
                        help="Minimum normalized partner entropy for extreme-hotspot exclusion (default: 0.80)")
    args = parser.parse_args()
    if args.retain_all_eligible_isoforms and args.disable_general_recurrence_rescue:
        parser.error("--retain-all-eligible-isoforms and --disable-general-recurrence-rescue are mutually exclusive")
    root = project_root(args.project_root)
    out = (Path(args.output_dir).resolve() if args.output_dir
           else root / "analysis" / "result" / "01.standardized_fusion_keys")
    out.mkdir(parents=True, exist_ok=True)
    whitelist = load_whitelist(root, args.sample_metadata)
    paralog_path = (Path(args.paralog_clusters).resolve() if args.paralog_clusters
                    else root / "STAR_FUSION_paralog_clusters.dat")
    if args.source_calls:
        source = Path(args.source_calls).resolve()
        if not source.is_file():
            raise SystemExit(f"Source calls not found: {source}")
        source_mode = "user_supplied_prebuilt_all_calls"
    else:
        source, _, _ = build_source_from_nr_metadata(
            root, whitelist, out, paralog_path, args.nr_metadata_root)
        source_mode = "direct_per_sample_nr_metadata_discovery"
    hgnc_path = find_hgnc(root, args.hgnc)
    gtf_path = find_ensembl_gtf(root, args.gtf)
    hgnc = load_ensembl_gtf(gtf_path, load_hgnc(hgnc_path))
    if hgnc_path is None:
        print("WARNING: HGNC annotation not found; using conservative symbol-pattern fallback", file=sys.stderr)
    if args.coordinate_tolerance < 0:
        raise SystemExit("--coordinate-tolerance must be >= 0")
    if min(args.min_isoform_reads, args.singleton_min_reads, args.parent_min_reads, args.recurrent_min_reads,
           args.recurrent_cell_lines, args.technical_libraries) < 1:
        raise SystemExit("confidence thresholds must all be >= 1")
    if min(args.ctat_min_ref_reads, args.ctat_min_nonref_reads,
           args.ctat_max_promiscuity) < 1:
        raise SystemExit("CTAT-style count thresholds must all be >= 1")
    if args.ctat_min_ffpm < 0 or not (0 <= args.ctat_min_pct_dominant <= 100):
        raise SystemExit("CTAT-style FFPM must be >=0 and dominant percentage must be 0..100")
    if min(args.hotspot_min_partners, args.hotspot_moderate_min_partners,
           args.hotspot_max_projects) < 1:
        raise SystemExit("hotspot count thresholds must all be >= 1")
    if not (0 <= args.hotspot_breakpoint_fraction <= 1 and
            0 <= args.hotspot_project_fraction <= 1 and
            0 < args.hotspot_extreme_quantile <= 1 and
            0 <= args.hotspot_extreme_min_entropy <= 1):
        raise SystemExit("hotspot fraction thresholds must be between 0 and 1")
    raw_source = source
    if not args.no_single_sample_ctat_filter:
        source, single_sample_input_rows, single_sample_abundance_rows = apply_single_sample_ctat_style_filter(
            raw_source, whitelist, out, args
        )
    else:
        single_sample_input_rows = single_sample_abundance_rows = -1
    breakpoint_map, isoform_map = build_distance_cluster_maps(
        source, whitelist, hgnc, args.coordinate_tolerance, out
    )

    gene_pair_samples, gene_pair_cells = defaultdict(set), defaultdict(set)
    event_samples, event_cells = defaultdict(set), defaultdict(set)
    isoform_samples, isoform_cells = defaultdict(set), defaultdict(set)
    isoform_cohort_cells = defaultdict(set)
    isoform_cell_samples = defaultdict(set)
    gene_pair_sample_support = defaultdict(int)
    event_sample_support, isoform_sample_support = defaultdict(int), defaultdict(int)
    source_samples, tagged_source_samples, included_samples = set(), set(), set()
    excluded_rows, total_rows, included_rows = 0, 0, 0
    artifact_excluded_rows = 0
    non_main_analysis_rows = 0
    excluded_by_sample = Counter()

    # Pass 1: calculate support and recurrence strictly inside the tag whitelist.
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            total_rows += 1
            sample = clean(row.get("sample_id"))
            source_samples.add(sample)
            if sample not in whitelist:
                excluded_rows += 1
                excluded_by_sample[sample or "<blank>"] += 1
                continue
            tagged_source_samples.add(sample)
            _, _, artifact_reasons, _ = pair_artifact_annotation(row, hgnc)
            if artifact_reasons:
                artifact_excluded_rows += 1
                continue
            if not yes(row.get("include_main_analysis")):
                non_main_analysis_rows += 1
                continue
            included_rows += 1
            included_samples.add(sample)
            tag = whitelist[sample]
            gh = digest(gene_pair_key(row))
            eh = digest(breakpoint_key(row, breakpoint_map))
            ih = digest(isoform_key(row, isoform_map, breakpoint_map))
            cell_identity = (tag["cohort"], tag["cancer"], tag["cell_line"])
            gene_pair_samples[gh].add(sample); gene_pair_cells[gh].add(cell_identity)
            event_samples[eh].add(sample); isoform_samples[ih].add(sample)
            event_cells[eh].add(cell_identity); isoform_cells[ih].add(cell_identity)
            isoform_cohort_cells[(tag["cohort"], ih)].add((tag["cancer"], tag["cell_line"]))
            isoform_cell_samples[(tag["cohort"], tag["cancer"], tag["cell_line"], ih)].add(sample)
            reads = support_reads(row)
            gene_pair_sample_support[(sample, gh)] += reads
            event_sample_support[(sample, eh)] += reads
            isoform_sample_support[(sample, ih)] += reads
            if total_rows % 250000 == 0:
                print(f"Pass 1: {total_rows:,} source rows", flush=True)

    pending_samples = sorted(set(whitelist) - tagged_source_samples)
    sample_audit = []
    for sample, tag in sorted(whitelist.items()):
        data_status = ("available" if sample in included_samples else
                       "available_only_excluded_artifact_calls" if sample in tagged_source_samples else
                       "pending_no_calls")
        sample_audit.append({**tag, "data_status": data_status,
                             "included_in_step01": str(sample in included_samples).upper()})
    write_tsv(out / "01_sample_inclusion_audit.tsv", sample_audit,
              ["sample_id", "cohort", "cell_line", "cancer", "project", "platform", "mapped_reads", "mapping_rate", "alignment_report_found", "data_status", "included_in_step01", "tag_file", "tag_line"])
    write_tsv(out / "01_excluded_source_samples.tsv",
              [{"sample_id": s, "source_row_count": n, "reason": "not_in_sample_workbook"}
               for s, n in sorted(excluded_by_sample.items())],
              ["sample_id", "source_row_count", "reason"])

    strong_hotspot_genes, hotspot_partner_p99, hotspot_partner_cutoff = identify_promiscuous_hotspots(
        source, whitelist, hgnc, breakpoint_map, isoform_map,
        isoform_sample_support, event_sample_support, isoform_cohort_cells,
        isoform_cell_samples, args, out
    )

    # Confidence pre-pass: establish the global parent-child relationship
    # before any output row is written. This lets every output carry a stable
    # event resolution label, independent of source row order.
    hc_gene_pairs, hc_events, hc_isoforms = set(), set(), set()
    gene_pair_to_hc_breakpoints = defaultdict(set)
    gene_pair_to_hc_isoforms = defaultdict(set)
    event_to_hc_isoforms = defaultdict(set)
    sample_gene_pair_to_hc_isoforms = defaultdict(set)
    sample_event_to_hc_isoforms = defaultdict(set)
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row_no, row in enumerate(csv.DictReader(handle, delimiter="\t"), 1):
            sample = clean(row.get("sample_id"))
            left_ann, right_ann, artifact_reasons, _ = pair_artifact_annotation(row, hgnc)
            if sample not in whitelist or artifact_reasons or not yes(row.get("include_main_analysis")):
                continue
            if (clean(row.get("left_gene")) in strong_hotspot_genes or
                    clean(row.get("right_gene")) in strong_hotspot_genes):
                continue
            gp = gene_pair_key(row)
            ep = breakpoint_key(row, breakpoint_map)
            ip = isoform_key(row, isoform_map, breakpoint_map)
            gh, eh, ih = digest(gp), digest(ep), digest(ip)
            isoform_hc, _ = confidence_decision(
                row, sample, eh, ih, whitelist[sample], isoform_sample_support,
                event_sample_support, isoform_cohort_cells, isoform_cell_samples,
                args.min_isoform_reads, args.singleton_min_reads, args.parent_min_reads,
                args.recurrent_min_reads, args.recurrent_cell_lines,
                args.technical_libraries, left_ann, right_ann,
                args.retain_all_eligible_isoforms,
                args.disable_general_recurrence_rescue
            )
            if isoform_hc:
                hc_isoforms.add(ip)
                hc_events.add(ep)
                hc_gene_pairs.add(gp)
                event_to_hc_isoforms[ep].add(ip)
                gene_pair_to_hc_breakpoints[gp].add(ep)
                gene_pair_to_hc_isoforms[gp].add(ip)
                sample_gene_pair_to_hc_isoforms[(sample, gh)].add(ih)
                sample_event_to_hc_isoforms[(sample, eh)].add(ih)
            if row_no % 250000 == 0:
                print(f"Confidence pre-pass: {row_no:,} source rows", flush=True)

    # Parent recurrence is also derived only from samples carrying at least
    # one HC isoform; raw low-confidence child calls do not contribute.
    derived_gene_pair_samples, derived_gene_pair_cells = defaultdict(set), defaultdict(set)
    derived_event_samples, derived_event_cells = defaultdict(set), defaultdict(set)
    for sample, gh in sample_gene_pair_to_hc_isoforms:
        tag = whitelist[sample]
        derived_gene_pair_samples[gh].add(sample)
        derived_gene_pair_cells[gh].add((tag["cohort"], tag["cancer"], tag["cell_line"]))
    for sample, eh in sample_event_to_hc_isoforms:
        tag = whitelist[sample]
        derived_event_samples[eh].add(sample)
        derived_event_cells[eh].add((tag["cohort"], tag["cancer"], tag["cell_line"]))

    # These must be exact identities under the isoform-anchored hierarchy.
    events_with_hc_isoform = hc_events & set(event_to_hc_isoforms)
    event_level_only = hc_events - events_with_hc_isoform
    isoform_parents_without_hc_event = set(event_to_hc_isoforms) - hc_events
    total_hc_events = len(hc_events)
    resolution_rows = [
        {"event_status": "High-confidence event with >=1 high-confidence isoform",
         "count": len(events_with_hc_isoform),
         "proportion": len(events_with_hc_isoform) / total_hc_events if total_hc_events else 0},
        {"event_status": "High-confidence event without a high-confidence isoform",
         "count": len(event_level_only),
         "proportion": len(event_level_only) / total_hc_events if total_hc_events else 0},
        {"event_status": "High-confidence isoform whose parent event is not high-confidence",
         "count": len(isoform_parents_without_hc_event),
         "proportion": len(isoform_parents_without_hc_event) / total_hc_events if total_hc_events else 0},
        {"event_status": "All high-confidence events", "count": total_hc_events,
         "proportion": 1.0 if total_hc_events else 0},
    ]
    write_tsv(out / "01_event_isoform_parent_child_statistics.tsv", resolution_rows,
              ["event_status", "count", "proportion"])
    breakpoint_resolution_rows = [
        {"breakpoint_status": x["event_status"].replace("event", "breakpoint").replace("Event", "Breakpoint"),
         "count": x["count"], "proportion": x["proportion"]}
        for x in resolution_rows
    ]
    write_tsv(out / "01_breakpoint_isoform_parent_child_statistics.tsv", breakpoint_resolution_rows,
              ["breakpoint_status", "count", "proportion"])

    hierarchy_rows = [
        {"feature_level": "gene_pair", "status": "All high-confidence gene pairs",
         "count": len(hc_gene_pairs)},
        {"feature_level": "gene_pair", "status": "HC gene pairs with >=1 HC breakpoint",
         "count": len(hc_gene_pairs & set(gene_pair_to_hc_breakpoints))},
        {"feature_level": "gene_pair", "status": "HC gene pairs without an HC breakpoint",
         "count": len(hc_gene_pairs - set(gene_pair_to_hc_breakpoints))},
        {"feature_level": "breakpoint", "status": "All high-confidence breakpoints",
         "count": len(hc_events)},
        {"feature_level": "breakpoint", "status": "HC breakpoints with >=1 HC isoform",
         "count": len(events_with_hc_isoform)},
        {"feature_level": "breakpoint", "status": "HC breakpoints without an HC isoform",
         "count": len(event_level_only)},
        {"feature_level": "isoform", "status": "All high-confidence isoforms",
         "count": len(hc_isoforms)},
    ]
    write_tsv(out / "01_gene_pair_breakpoint_isoform_statistics.tsv", hierarchy_rows,
              ["feature_level", "status", "count"])

    combined_path = out / "01_standardized_high_confidence_calls.tsv.gz"
    gene_pair_path = out / "01_high_confidence_gene_pair_sample_calls.tsv.gz"
    breakpoint_path = out / "01_high_confidence_breakpoint_sample_calls.tsv.gz"
    event_path = out / "01_high_confidence_event_sample_calls.tsv.gz"  # compatibility alias
    isoform_path = out / "01_high_confidence_isoform_sample_calls.tsv.gz"
    artifact_path = out / "01_excluded_double_ribosomal_or_pseudogene_calls.tsv.gz"
    hotspot_path = out / "01_excluded_promiscuous_hotspot_calls.tsv.gz"
    reason_counts = Counter(); retained = Counter()
    seen_gene_pairs, seen_events, seen_isoforms = set(), set(), set()
    global_isoform_entities = {}
    artifact_feature_summary = defaultdict(
        lambda: {"source_rows": 0, "samples": set(), "cohorts": set(),
                 "exclusion_reasons": set()}
    )

    # Pass 2: only HC isoform rows enter the main analysis. Parent breakpoint
    # and gene-pair sample calls are deterministically collapsed from them.
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        artifact_extra = ["left_partner_class", "right_partner_class", "fusion_rna_special_class", "artifact_exclusion_reason",
                          "main_analysis_eligible_after_step01"]
        extra = ["gene_pair_key_primary", "breakpoint_key_primary", "event_key_original", "event_key_primary", "isoform_key_full_length", "isoform_key_strict",
                 "isoform_key_primary", "event_sample_support_reads", "isoform_sample_support_reads",
                 "breakpoint_sample_support_reads", "breakpoint_sample_count", "breakpoint_cell_line_count",
                 "breakpoint_high_confidence", "breakpoint_high_confidence_reason", "breakpoint_resolution_status",
                 "gene_pair_sample_support_reads", "gene_pair_sample_count", "gene_pair_cell_line_count",
                 "gene_pair_high_confidence", "gene_pair_high_confidence_reason",
                 "event_sample_count", "event_cell_line_count", "isoform_sample_count", "isoform_cell_line_count",
                 "event_high_confidence", "event_high_confidence_reason", "isoform_high_confidence",
                 "isoform_high_confidence_reason", "high_confidence_isoform_count",
                 "has_high_confidence_isoform", "event_resolution_status", "sample_whitelist_status"] + artifact_extra
        fields = list(reader.fieldnames or []) + [x for x in extra if x not in (reader.fieldnames or [])]
        gene_pair_fields = ["sample_id", "cohort", "cell_line", "cancer", "feature_level", "feature_id",
                            "fusion_name", "left_gene", "right_gene", "sample_support_reads", "sample_count",
                            "cell_line_count", "high_confidence_reason", "high_confidence_breakpoint_count",
                            "high_confidence_isoform_count", "left_partner_class", "right_partner_class",
                            "fusion_rna_special_class", "artifact_exclusion_reason", "main_analysis_eligible_after_step01"]
        event_fields = ["sample_id", "cohort", "cell_line", "cancer", "feature_level", "feature_id", "fusion_name", "left_gene",
                        "right_gene", "sample_support_reads", "sample_count", "cell_line_count", "high_confidence_reason",
                        "high_confidence_isoform_count", "has_high_confidence_isoform", "breakpoint_resolution_status",
                        "event_resolution_status",
                        "left_partner_class", "right_partner_class", "artifact_exclusion_reason",
                        "fusion_rna_special_class", "main_analysis_eligible_after_step01"]
        iso_fields = event_fields[:4] + ["feature_level", "feature_id", "breakpoint_id", "event_id", "gene_pair_id", "fusion_name", "left_gene", "right_gene", "splice_type",
                                        "internal_junction_chain", "sample_support_reads", "sample_count", "cell_line_count",
                                        "high_confidence_reason", "parent_breakpoint_high_confidence",
                                        "parent_breakpoint_resolution_status", "parent_event_high_confidence",
                                        "parent_event_resolution_status", "left_partner_class", "right_partner_class",
                                        "fusion_rna_special_class", "artifact_exclusion_reason", "main_analysis_eligible_after_step01"]
        artifact_fields = list(reader.fieldnames or []) + [x for x in artifact_extra if x not in (reader.fieldnames or [])]
        with gzip.open(combined_path, "wt", encoding="utf-8", newline="") as combined_handle, \
             gzip.open(gene_pair_path, "wt", encoding="utf-8", newline="") as gene_pair_handle, \
             gzip.open(breakpoint_path, "wt", encoding="utf-8", newline="") as breakpoint_handle, \
             gzip.open(event_path, "wt", encoding="utf-8", newline="") as event_handle, \
             gzip.open(isoform_path, "wt", encoding="utf-8", newline="") as iso_handle, \
             gzip.open(artifact_path, "wt", encoding="utf-8", newline="") as artifact_handle, \
             gzip.open(hotspot_path, "wt", encoding="utf-8", newline="") as hotspot_handle:
            combined_writer = csv.DictWriter(combined_handle, delimiter="\t", fieldnames=fields, extrasaction="ignore")
            gene_pair_writer = csv.DictWriter(gene_pair_handle, delimiter="\t", fieldnames=gene_pair_fields, extrasaction="ignore")
            breakpoint_writer = csv.DictWriter(breakpoint_handle, delimiter="\t", fieldnames=event_fields, extrasaction="ignore")
            event_writer = csv.DictWriter(event_handle, delimiter="\t", fieldnames=event_fields, extrasaction="ignore")
            iso_writer = csv.DictWriter(iso_handle, delimiter="\t", fieldnames=iso_fields, extrasaction="ignore")
            artifact_writer = csv.DictWriter(artifact_handle, delimiter="\t", fieldnames=artifact_fields,
                                             extrasaction="ignore")
            hotspot_writer = csv.DictWriter(hotspot_handle, delimiter="\t", fieldnames=artifact_fields,
                                            extrasaction="ignore")
            combined_writer.writeheader(); gene_pair_writer.writeheader(); breakpoint_writer.writeheader()
            event_writer.writeheader(); iso_writer.writeheader(); artifact_writer.writeheader()
            hotspot_writer.writeheader()
            for row_no, row in enumerate(reader, 1):
                sample = clean(row.get("sample_id"))
                if sample not in whitelist:
                    continue
                tag = whitelist[sample]
                row.update({"sample_id": sample, "cohort": tag["cohort"], "cell_line": tag["cell_line"], "cancer": tag["cancer"]})
                left_ann, right_ann, artifact_reasons, special_classes = pair_artifact_annotation(row, hgnc)
                is_hotspot = (clean(row.get("left_gene")) in strong_hotspot_genes or
                              clean(row.get("right_gene")) in strong_hotspot_genes)
                if is_hotspot:
                    artifact_reasons = list(artifact_reasons) + [
                        "promiscuous_hotspot_many_partners_same_breakpoint_single_project"
                    ]
                row.update({"left_partner_class": left_ann["class"],
                            "right_partner_class": right_ann["class"],
                            "fusion_rna_special_class": ";".join(special_classes) or "none",
                            "artifact_exclusion_reason": ";".join(artifact_reasons),
                            "main_analysis_eligible_after_step01": str(not artifact_reasons).upper()})
                if artifact_reasons:
                    artifact_writer.writerow(row)
                    if is_hotspot:
                        hotspot_writer.writerow(row)
                        retained["promiscuous_hotspot_excluded_source_rows"] += 1
                    retained["artifact_excluded_source_rows"] += 1
                    key = exact_breakpoint_key(row)
                    summary = artifact_feature_summary[key]
                    summary["source_rows"] += 1
                    summary["samples"].add(sample)
                    summary["cohorts"].add(tag["cohort"])
                    summary["fusion_name"] = clean(row.get("fusion_name"))
                    summary["left_gene"] = clean(row.get("left_gene"))
                    summary["right_gene"] = clean(row.get("right_gene"))
                    summary["left_partner_class"] = left_ann["class"]
                    summary["right_partner_class"] = right_ann["class"]
                    summary["exclusion_reasons"].update(artifact_reasons)
                    continue
                gp = gene_pair_key(row)
                ep = breakpoint_key(row, breakpoint_map)
                ip = isoform_key(row, isoform_map, breakpoint_map)
                gh, eh, ih = digest(gp), digest(ep), digest(ip)
                grs = gene_pair_sample_support[(sample, gh)]
                ers, irs = event_sample_support[(sample, eh)], isoform_sample_support[(sample, ih)]
                gs, gc = len(derived_gene_pair_samples[gh]), len(derived_gene_pair_cells[gh])
                es, ec = len(derived_event_samples[eh]), len(derived_event_cells[eh])
                ins, inc = len(isoform_samples[ih]), len(isoform_cells[ih])
                iso_hc, iso_reasons = confidence_decision(
                    row, sample, eh, ih, tag, isoform_sample_support,
                    event_sample_support, isoform_cohort_cells, isoform_cell_samples,
                    args.min_isoform_reads, args.singleton_min_reads, args.parent_min_reads,
                    args.recurrent_min_reads, args.recurrent_cell_lines,
                    args.technical_libraries, left_ann, right_ann,
                    args.retain_all_eligible_isoforms,
                    args.disable_general_recurrence_rescue
                )
                homology_ok = yes(row.get("include_main_analysis"))
                iso_hc = iso_hc and homology_ok
                if not iso_hc:
                    continue
                gene_pair_hc = (sample, gh) in sample_gene_pair_to_hc_isoforms
                event_hc = (sample, eh) in sample_event_to_hc_isoforms
                gene_pair_reasons = ["derived_from_high_confidence_isoform"]
                event_reasons = ["derived_from_high_confidence_isoform"]
                # Parent-level support is the de-duplicated sum of retained HC
                # isoform sample support, not support from discarded isoforms.
                grs = sum(isoform_sample_support[(sample, x)]
                          for x in sample_gene_pair_to_hc_isoforms[(sample, gh)])
                ers = sum(isoform_sample_support[(sample, x)]
                          for x in sample_event_to_hc_isoforms[(sample, eh)])
                hc_isoform_count = len(event_to_hc_isoforms.get(ep, set()))
                has_hc_isoform = hc_isoform_count > 0
                resolution_status = "HC breakpoint derived from HC isoform"
                row.update({
                    "gene_pair_key_primary": gp, "breakpoint_key_primary": ep,
                    "event_key_original": clean(row.get("event_key")), "event_key_primary": ep,
                    "isoform_key_full_length": clean(row.get("isoform_key")), "isoform_key_strict": isoform_key_strict(row),
                    "isoform_key_primary": ip, "gene_pair_sample_support_reads": grs,
                    "gene_pair_sample_count": gs, "gene_pair_cell_line_count": gc,
                    "gene_pair_high_confidence": str(gene_pair_hc).upper(),
                    "gene_pair_high_confidence_reason": ";".join(gene_pair_reasons) if gene_pair_hc else "",
                    "event_sample_support_reads": ers, "isoform_sample_support_reads": irs,
                    "event_sample_count": es, "event_cell_line_count": ec, "isoform_sample_count": ins,
                    "breakpoint_sample_support_reads": ers, "breakpoint_sample_count": es,
                    "breakpoint_cell_line_count": ec, "breakpoint_high_confidence": str(event_hc).upper(),
                    "breakpoint_high_confidence_reason": ";".join(event_reasons) if event_hc else "",
                    "breakpoint_resolution_status": resolution_status,
                    "isoform_cell_line_count": inc, "event_high_confidence": str(event_hc).upper(),
                    "event_high_confidence_reason": ";".join(event_reasons) if event_hc else "",
                    "isoform_high_confidence": str(iso_hc).upper(),
                    "isoform_high_confidence_reason": ";".join(iso_reasons) if iso_hc else "",
                    "high_confidence_isoform_count": hc_isoform_count,
                    "has_high_confidence_isoform": str(has_hc_isoform).upper(),
                    "event_resolution_status": resolution_status,
                    "sample_whitelist_status": "included",
                    "artifact_exclusion_reason": "",
                    "main_analysis_eligible_after_step01": "TRUE"
                })
                combined_writer.writerow(row)
                retained["combined_rows"] += 1
                if gene_pair_hc and (sample, gh) not in seen_gene_pairs:
                    seen_gene_pairs.add((sample, gh)); retained["gene_pair_sample_calls"] += 1
                    gene_pair_writer.writerow({
                        "sample_id": sample, "cohort": tag["cohort"], "cell_line": tag["cell_line"],
                        "cancer": tag["cancer"], "feature_level": "gene_pair", "feature_id": gp,
                        "fusion_name": row.get("fusion_name", ""), "left_gene": row.get("left_gene", ""),
                        "right_gene": row.get("right_gene", ""), "sample_support_reads": grs,
                        "sample_count": gs, "cell_line_count": gc,
                        "high_confidence_reason": ";".join(gene_pair_reasons),
                        "high_confidence_breakpoint_count": len(gene_pair_to_hc_breakpoints.get(gp, set())),
                        "high_confidence_isoform_count": len(gene_pair_to_hc_isoforms.get(gp, set())),
                        "left_partner_class": left_ann["class"], "right_partner_class": right_ann["class"],
                        "fusion_rna_special_class": ";".join(special_classes) or "none",
                        "artifact_exclusion_reason": "", "main_analysis_eligible_after_step01": "TRUE"
                    })
                    reason_counts.update(gene_pair_reasons)
                if event_hc and (sample, eh) not in seen_events:
                    seen_events.add((sample, eh)); retained["event_sample_calls"] += 1
                    breakpoint_row = {"sample_id": sample, "cohort": tag["cohort"], "cell_line": tag["cell_line"],
                                           "cancer": tag["cancer"], "feature_level": "breakpoint",
                                           "feature_id": ep, "fusion_name": row.get("fusion_name", ""),
                                           "left_gene": row.get("left_gene", ""), "right_gene": row.get("right_gene", ""),
                                           "sample_support_reads": ers, "sample_count": es, "cell_line_count": ec,
                                           "high_confidence_reason": ";".join(event_reasons),
                                           "high_confidence_isoform_count": hc_isoform_count,
                                           "has_high_confidence_isoform": str(has_hc_isoform).upper(),
                                           "breakpoint_resolution_status": resolution_status,
                                           "event_resolution_status": resolution_status,
                                           "left_partner_class": left_ann["class"],
                                           "right_partner_class": right_ann["class"],
                                           "fusion_rna_special_class": ";".join(special_classes) or "none",
                                           "artifact_exclusion_reason": "",
                                           "main_analysis_eligible_after_step01": "TRUE"}
                    breakpoint_writer.writerow(breakpoint_row)
                    event_writer.writerow(breakpoint_row)
                    reason_counts.update(event_reasons)
                if iso_hc and (sample, ih) not in seen_isoforms:
                    seen_isoforms.add((sample, ih)); retained["isoform_sample_calls"] += 1
                    iso_writer.writerow({"sample_id": sample, "cohort": tag["cohort"], "cell_line": tag["cell_line"],
                                         "cancer": tag["cancer"], "feature_level": "isoform", "feature_id": ip,
                                         "breakpoint_id": ep, "event_id": ep, "gene_pair_id": gp,
                                         "fusion_name": row.get("fusion_name", ""), "left_gene": row.get("left_gene", ""),
                                         "right_gene": row.get("right_gene", ""), "splice_type": row.get("splice_type", ""),
                                         "internal_junction_chain": row.get("internal_junction_chain", ""),
                                         "sample_support_reads": irs, "sample_count": ins, "cell_line_count": inc,
                                         "high_confidence_reason": ";".join(iso_reasons),
                                         "parent_breakpoint_high_confidence": str(ep in hc_events).upper(),
                                         "parent_breakpoint_resolution_status": resolution_status,
                                         "parent_event_high_confidence": str(ep in hc_events).upper(),
                                         "parent_event_resolution_status": resolution_status,
                                         "left_partner_class": left_ann["class"],
                                         "right_partner_class": right_ann["class"],
                                         "fusion_rna_special_class": ";".join(special_classes) or "none",
                                         "artifact_exclusion_reason": "",
                                         "main_analysis_eligible_after_step01": "TRUE"})
                    entity = global_isoform_entities.setdefault(ip, {
                        **global_isoform_structure(ip),
                        "samples": set(), "cell_lines": set(), "cancers": set(),
                        "cohorts": set(), "projects": set(), "platforms": set(),
                        "support_by_sample": {},
                        "representative_structure_rank": None,
                    })
                    entity["samples"].add(sample)
                    entity["cell_lines"].add(tag["cell_line"])
                    entity["cancers"].add(tag["cancer"])
                    entity["cohorts"].add(tag["cohort"])
                    if clean(tag.get("project")):
                        entity["projects"].add(clean(tag.get("project")))
                    if clean(tag.get("platform")):
                        entity["platforms"].add(clean(tag.get("platform")))
                    entity["support_by_sample"][sample] = irs
                    # Retain one deterministic source structure for direct
                    # feature-level reference reconstruction.  Prefer a row
                    # that exactly equals the canonical feature key, then the
                    # best-supported and longest representative.  These are
                    # structural coordinates only; this does not re-cluster or
                    # re-filter the global HC entity.
                    structure_rank = (
                        int(isoform_key_strict(row) == ip),
                        int(bool(clean(row.get("left_local_breakpoint")) and
                                 clean(row.get("right_local_breakpoint")))),
                        irs,
                        number(row.get("representative_sequence_length")),
                        clean(row.get("nr_isoform_id")),
                        sample,
                    )
                    if (clean(row.get("representative_block_chain")) and
                            (entity["representative_structure_rank"] is None or
                             structure_rank > entity["representative_structure_rank"])):
                        entity["representative_structure_rank"] = structure_rank
                        entity["representative_block_chain"] = clean(row.get("representative_block_chain"))
                        entity["representative_strand"] = clean(row.get("strand")) or "."
                        entity["representative_sample_id"] = sample
                        entity["representative_nr_isoform_id"] = clean(row.get("nr_isoform_id"))
                        entity["representative_sequence_length"] = number(
                            row.get("representative_sequence_length"))
                        entity["left_local_breakpoint"] = clean(row.get("left_local_breakpoint"))
                        entity["right_local_breakpoint"] = clean(row.get("right_local_breakpoint"))
                        entity["local_breakpoint_source"] = clean(row.get("local_breakpoint_source"))
                    reason_counts.update(iso_reasons)
                if row_no % 250000 == 0:
                    print(f"Pass 2: {row_no:,} source rows", flush=True)

    global_isoform_path = out / "01_high_confidence_isoforms.tsv.gz"
    global_isoform_fields = [
        "feature_id", "breakpoint_id", "gene_pair_id", "fusion_name",
        "left_gene", "right_gene", "left_breakpoint", "right_breakpoint",
        "splice_type", "internal_junction_chain", "sample_count",
        "representative_block_chain", "representative_strand",
        "representative_sample_id", "representative_nr_isoform_id",
        "representative_sequence_length",
        "left_local_breakpoint", "right_local_breakpoint", "local_breakpoint_source",
        "cell_line_count", "cancer_count", "cohort_count", "project_count",
        "platform_count", "total_support_reads", "max_sample_support_reads",
        "samples", "cell_lines", "cancers", "cohorts", "projects", "platforms",
        "entity_level", "canonical_structure_source",
    ]
    with gzip.open(global_isoform_path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=global_isoform_fields,
                                extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for feature_id in sorted(global_isoform_entities):
            entity = global_isoform_entities[feature_id]
            support_values = list(entity["support_by_sample"].values())
            entity.pop("representative_structure_rank", None)
            writer.writerow({
                **entity,
                "sample_count": len(entity["samples"]),
                "cell_line_count": len(entity["cell_lines"]),
                "cancer_count": len(entity["cancers"]),
                "cohort_count": len(entity["cohorts"]),
                "project_count": len(entity["projects"]),
                "platform_count": len(entity["platforms"]),
                "total_support_reads": sum(support_values),
                "max_sample_support_reads": max(support_values, default=0),
                "samples": ",".join(sorted(entity["samples"])),
                "cell_lines": ",".join(sorted(entity["cell_lines"])),
                "cancers": ",".join(sorted(entity["cancers"])),
                "cohorts": ",".join(sorted(entity["cohorts"])),
                "projects": ",".join(sorted(entity["projects"])),
                "platforms": ",".join(sorted(entity["platforms"])),
                "entity_level": "global_isoform",
                "canonical_structure_source": "standardized_feature_id",
            })

    artifact_summary_rows = []
    for feature_id, x in sorted(artifact_feature_summary.items()):
        artifact_summary_rows.append({"feature_id": feature_id, "fusion_name": x.get("fusion_name", ""),
                                      "left_gene": x.get("left_gene", ""), "right_gene": x.get("right_gene", ""),
                                      "left_partner_class": x.get("left_partner_class", ""),
                                      "right_partner_class": x.get("right_partner_class", ""),
                                      "source_row_count": x["source_rows"], "sample_count": len(x["samples"]),
                                      "cohort_count": len(x["cohorts"]),
                                      "samples": ",".join(sorted(x["samples"])),
                                      "cohorts": ",".join(sorted(x["cohorts"])),
                                      "exclusion_reason": ";".join(sorted(x["exclusion_reasons"]))})
    write_tsv(out / "01_excluded_double_ribosomal_or_pseudogene_events.tsv", artifact_summary_rows,
              ["feature_id", "fusion_name", "left_gene", "right_gene", "left_partner_class",
               "right_partner_class", "source_row_count", "sample_count", "cohort_count", "samples",
               "cohorts", "exclusion_reason"])

    global_local_breakpoint_sources = Counter(
        clean(entity.get("local_breakpoint_source")) or "MISSING"
        for entity in global_isoform_entities.values())
    audit = [
        ("project_root", root), ("source_calls_before_single_sample_filter", raw_source),
        ("source_calls", source), ("source_mode", source_mode),
        ("single_sample_ctat_style_filter_enabled", not args.no_single_sample_ctat_filter),
        ("single_sample_ctat_style_input_rows", single_sample_input_rows),
        ("single_sample_ctat_style_abundance_pass_rows", single_sample_abundance_rows),
        ("single_sample_ctat_style_ref_min_reads", args.ctat_min_ref_reads),
        ("single_sample_ctat_style_nonref_min_reads", args.ctat_min_nonref_reads),
        ("single_sample_ctat_style_min_reconstructed_ffpm", args.ctat_min_ffpm),
        ("single_sample_ctat_style_missing_ffpm_policy",
         "exclude" if args.ctat_require_ffpm else "retain_and_audit"),
        ("single_sample_ctat_style_max_promiscuity", args.ctat_max_promiscuity),
        ("single_sample_ctat_style_min_pct_dominant", args.ctat_min_pct_dominant),
        ("single_sample_ctat_style_scope_note",
         "reconstructed from NR support and mapped reads; not an exact CTAT-final replay; BLAST similarity is represented by the separate paralog/pseudogene screen"),
        ("paralog_clusters", paralog_path if paralog_path.is_file() else "not_found"),
        ("output_directory", out),
        ("tagged_cancer_samples", sum(x["cohort"] == "Cancer" for x in whitelist.values())),
        ("tagged_normal_samples", sum(x["cohort"] == "Normal" for x in whitelist.values())),
        ("tagged_samples_total", len(whitelist)), ("tagged_samples_with_source_calls", len(tagged_source_samples)),
        ("tagged_samples_with_main_eligible_calls", len(included_samples)),
        ("tagged_samples_pending_no_calls", len(pending_samples)), ("source_rows_total", total_rows),
        ("source_rows_from_tagged_samples_after_artifact_exclusion", included_rows),
        ("source_rows_excluded_not_in_tags", excluded_rows),
        ("source_rows_excluded_artifact_partner_or_mitochondrial", artifact_excluded_rows),
        ("source_rows_excluded_include_main_analysis_false", non_main_analysis_rows),
        ("unique_events_excluded_artifact_partner_or_mitochondrial", len(artifact_feature_summary)),
        ("promiscuous_hotspot_partner_count_p99", hotspot_partner_p99),
        ("promiscuous_hotspot_strong_partner_cutoff", hotspot_partner_cutoff),
        ("promiscuous_hotspot_genes_excluded", len(strong_hotspot_genes)),
        ("promiscuous_hotspot_gene_list", ",".join(sorted(strong_hotspot_genes))),
        ("promiscuous_hotspot_source_rows_excluded", retained["promiscuous_hotspot_excluded_source_rows"]),
        ("high_confidence_gene_pair_sample_calls", retained["gene_pair_sample_calls"]),
        ("high_confidence_breakpoint_sample_calls", retained["event_sample_calls"]),
        ("high_confidence_event_sample_calls_legacy_alias", retained["event_sample_calls"]),
        ("high_confidence_isoform_sample_calls", retained["isoform_sample_calls"]),
        ("global_high_confidence_isoform_entities", len(global_isoform_entities)),
        ("global_high_confidence_isoform_table", global_isoform_path),
        ("global_isoforms_with_direct_local_breakpoints",
         sum(count for status, count in global_local_breakpoint_sources.items()
             if status not in {"MISSING", "AMBIGUOUS_PRELIMINARY_LOCAL_BREAKPOINTS",
                               "NO_PRELIMINARY_LOCAL_BREAKPOINT"})),
        ("global_local_breakpoint_source_counts",
         ";".join(f"{status}:{count}" for status, count in
                  sorted(global_local_breakpoint_sources.items()))),
        ("unique_high_confidence_gene_pairs", len(hc_gene_pairs)),
        ("unique_high_confidence_breakpoints", total_hc_events),
        ("hc_events_with_hc_isoform", len(events_with_hc_isoform)),
        ("hc_events_without_hc_isoform", len(event_level_only)),
        ("hc_isoform_parents_without_hc_event", len(isoform_parents_without_hc_event)),
        ("combined_retained_source_rows", retained["combined_rows"]),
        ("gene_pair_definition", "direction-preserving left_gene + right_gene; breakpoints ignored"),
        ("coordinate_tolerance_bp", args.coordinate_tolerance),
        ("coordinate_cluster_representative", "breakpoint: highest summed support; isoform: longest exact observed internal chain then highest summed support; lexical tie-break"),
        ("coordinate_cluster_linkage", "representative-constrained; no single-link chaining; no rounding or coordinate rewriting"),
        ("breakpoint_definition", "gene/fusion identity + left/right breakpoints; both true coordinate distances must be within tolerance of the exact observed representative"),
        ("event_terminology", "renamed to breakpoint; legacy event output retained as an identical compatibility alias"),
        ("isoform_definition", "primary breakpoint + splice type + orientation-normalised internal junction chain; overlapping coordinates must be within tolerance of the exact longest-first observed representative; strict terminal prefix/suffix chains collapse, internal junction differences remain distinct"),
        ("hierarchy_mode", "strict_isoform_anchored_nested_hierarchy"),
        ("gene_pair_HC_rule", "derived from >=1 high-confidence isoform; no independent gene-pair filtering"),
        ("breakpoint_HC_rule", "derived from >=1 high-confidence isoform; no independent breakpoint filtering"),
        ("retain_all_eligible_isoforms_experiment", args.retain_all_eligible_isoforms),
        ("disable_general_recurrence_rescue_experiment", args.disable_general_recurrence_rescue),
        ("isoform_HC_rule", "EXPERIMENTAL: all prefilter/artifact-eligible isoforms retained; sample-support and cross-sample recurrence gates bypassed" if args.retain_all_eligible_isoforms else (f"EXPERIMENTAL: ordinary isoforms require direct sample support >=max({args.min_isoform_reads}, {args.singleton_min_reads}); general biological/technical recurrence cannot rescue lower-support ordinary isoforms; special ribosomal/resolved-pseudogene rules unchanged" if args.disable_general_recurrence_rescue else f"unreplicated exact isoform reads >=max({args.min_isoform_reads}, singleton threshold={args.singleton_min_reads}) OR biological same-cohort cell-line recurrence >={args.recurrent_cell_lines} with local reads >={args.recurrent_min_reads} OR technical same-cell-line library recurrence >={args.technical_libraries} with local reads >={args.recurrent_min_reads}; parent breakpoint support alone cannot rescue a weak singleton")),
        ("recurrence_scope", "biological recurrence uses independent cell-line identities within cohort; technical recurrence uses distinct libraries from the identical cell line and is explicitly labelled"),
        ("main_filter", "include_main_analysis=TRUE; HLA, mitochondrial, unresolved parent-pseudogene and strong promiscuous-hotspot calls excluded; experimental retain-all mode bypasses ribosomal/resolved-pseudogene special HC rescue" if args.retain_all_eligible_isoforms else "include_main_analysis=TRUE; HLA, mitochondrial, unresolved parent-pseudogene and strong promiscuous-hotspot calls excluded; ribosomal and resolved-pseudogene calls require special isoform-level rescue"),
        ("strong_promiscuous_hotspot_rule", f"partner_count >= max({args.hotspot_min_partners}, empirical P99={hotspot_partner_p99}) AND dominant gene-side breakpoint fraction >={args.hotspot_breakpoint_fraction} AND dominant project fraction >={args.hotspot_project_fraction} AND project_count <={args.hotspot_max_projects}"),
        ("extreme_promiscuous_hotspot_rule", f"partner_count >= empirical quantile {args.hotspot_extreme_quantile} AND normalized partner entropy >={args.hotspot_extreme_min_entropy}; project-independent"),
        ("moderate_promiscuous_hotspot_rule", f"partner_count >= max({args.hotspot_moderate_min_partners}, empirical P99={hotspot_partner_p99}) and >=2 supportive flags; audited but not excluded"),
        ("ribosomal_rescue", "ONLY_REF_SPLICE AND isoform sample reads >=5 AND recurrence in >=2 independent same-cohort cell-line identities"),
        ("resolved_pseudogene_rescue", f"singleton ONLY_REF_SPLICE with sample reads >={args.singleton_min_reads} OR sample reads >={args.recurrent_min_reads} with same-cohort biological cell-line recurrence >={args.recurrent_cell_lines}"),
        ("hgnc_annotation", hgnc_path or "not_found_symbol_fallback"),
        ("ensembl_gtf_annotation", gtf_path),
    ]
    audit.extend((f"retained_{reason}", count) for reason, count in sorted(reason_counts.items()))
    write_tsv(out / "01_build_audit.tsv", [{"metric": k, "value": v} for k, v in audit], ["metric", "value"])
    print(f"Completed: {out}")
    print(f"Tagged samples with calls: {len(included_samples):,}; pending: {len(pending_samples):,}")
    print(f"HC gene-pair sample-calls: {retained['gene_pair_sample_calls']:,}")
    print(f"HC breakpoint sample-calls: {retained['event_sample_calls']:,}")
    print(f"HC isoform sample-calls: {retained['isoform_sample_calls']:,}")
    print(f"Global HC isoform entities: {len(global_isoform_entities):,}")


if __name__ == "__main__":
    csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
    main()
