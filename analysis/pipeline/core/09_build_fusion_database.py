#!/usr/bin/env python3
"""Build the normalized Fusion-longread SQLite core database from Step 00/01."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1.2.0"
BP_RE = re.compile(r"^([^:]+):(\d+):([+-])$")


def clean(value):
    return str(value or "").strip()


def nullable(value):
    value = clean(value)
    return value if value and value != "." else None


def integer(value):
    try:
        return int(float(clean(value)))
    except (TypeError, ValueError):
        return None


def real(value):
    try:
        return float(clean(value).rstrip("%"))
    except (TypeError, ValueError):
        return None


def boolean(value):
    value = clean(value).upper()
    if value in {"TRUE", "T", "YES", "Y", "1", "PASS"}:
        return 1
    if value in {"FALSE", "F", "NO", "N", "0", "FAIL"}:
        return 0
    return None


def reader(path):
    opener = gzip.open if path.suffix == ".gz" else open
    handle = opener(path, "rt", encoding="utf-8-sig", newline="")
    return handle, csv.DictReader(handle, delimiter="\t")


def require_files(paths):
    missing = [str(x) for x in paths if not x.is_file()]
    if missing:
        raise SystemExit("Missing required input files:\n" + "\n".join(missing))


def fingerprint(paths):
    digest = hashlib.sha256()
    for path in paths:
        stat = path.stat()
        digest.update(str(path.resolve()).encode("utf-8"))
        digest.update(str(stat.st_size).encode("ascii"))
        with path.open("rb") as handle:
            digest.update(handle.read(1024 * 1024))
    return digest.hexdigest()


def parse_breakpoint(value):
    match = BP_RE.match(clean(value))
    if not match:
        return None, None, None
    return match.group(1), int(match.group(2)), match.group(3)


def breakpoint_parts(feature_id):
    parts = clean(feature_id).split("|")
    if len(parts) < 5:
        return (None,) * 6
    return (*parse_breakpoint(parts[3]), *parse_breakpoint(parts[4]))


def insert_samples(connection, metadata):
    sql = """INSERT INTO sample (
        sample_id,cohort,cell_line,cancer,project,platform,instrument,source_database,
        sex,selection_method,cellosaurus,total_reads,mapped_reads,mapping_rate,bam_size,
        alignment_qc_status,alignment_qc_reason,alignment_report_found,
        alignment_report_path,alignment_completed_at,alignment_elapsed,input_fastq,
        output_bam,reference_mmi) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
    rows = []
    handle, records = reader(metadata)
    try:
        for row in records:
            rows.append((
                clean(row["sample_id"]), clean(row["cohort"]), nullable(row.get("cell_line")),
                nullable(row.get("cancer")), nullable(row.get("project")), nullable(row.get("platform")),
                nullable(row.get("instrument")), nullable(row.get("database")), nullable(row.get("sex")),
                nullable(row.get("selection")), nullable(row.get("cellosaurus")), integer(row.get("total_reads")),
                integer(row.get("mapped_reads")), real(row.get("mapping_rate")), nullable(row.get("bam_size")),
                nullable(row.get("alignment_qc_status")), nullable(row.get("alignment_qc_reason")),
                boolean(row.get("alignment_report_found")), nullable(row.get("alignment_report_path")),
                nullable(row.get("alignment_completed_at")), nullable(row.get("alignment_elapsed")),
                nullable(row.get("input_fastq")), nullable(row.get("output_bam")), nullable(row.get("reference_mmi")),
            ))
    finally:
        handle.close()
    connection.executemany(sql, rows)


def insert_provenance(connection, metadata, run_id, source_fingerprint, created_at):
    """Normalize file locations and alignment execution metadata.

    Legacy path columns remain populated for schema-1.x readers, but new code
    should use these provenance tables.
    """
    dataset_id = f"cancer_metadata_{source_fingerprint[:16]}"
    connection.execute(
        "INSERT INTO dataset_version VALUES (?,?,?,?,?,?)",
        (dataset_id, "Fusion-longread cancer sample inventory", run_id,
         str(metadata), source_fingerprint, created_at),
    )
    executions = []
    assets = []
    handle, records = reader(metadata)
    try:
        for row in records:
            sample_id = clean(row["sample_id"])
            execution_id = f"alignment_{hashlib.sha256((run_id + '|' + sample_id).encode()).hexdigest()[:20]}"
            qc = clean(row.get("alignment_qc_status")).upper()
            status = "completed" if qc in {"PASS", "COMPLETED", "OK"} else "unknown"
            executions.append((
                execution_id, run_id, sample_id, "long-read alignment", None, None,
                nullable(row.get("alignment_completed_at")), nullable(row.get("alignment_elapsed")),
                status, "{}",
            ))
            for role, column, size_column in (
                ("input_fastq", "input_fastq", None),
                ("output_bam", "output_bam", "bam_size"),
                ("alignment_report", "alignment_report_path", None),
                ("reference_index", "reference_mmi", None),
            ):
                uri = nullable(row.get(column))
                if uri:
                    assets.append((sample_id, dataset_id, execution_id, role, uri,
                                   nullable(row.get(size_column)) if size_column else None, None))
    finally:
        handle.close()
    connection.executemany(
        """INSERT INTO workflow_execution
           (execution_id,run_id,sample_id,workflow_name,workflow_version,started_at,completed_at,
            elapsed,status,parameter_json) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        executions,
    )
    connection.executemany(
        """INSERT INTO data_asset
           (sample_id,dataset_version_id,execution_id,asset_role,uri,size_text,checksum_sha256)
           VALUES (?,?,?,?,?,?,?)""",
        assets,
    )


def insert_run_status(connection, path, run_id):
    sql = "INSERT INTO sample_run_status VALUES (?,?,?,?,?,?)"
    handle, records = reader(path)
    try:
        rows = [(run_id, clean(r["sample_id"]), boolean(r.get("included_in_step01")) or 0,
                 clean(r.get("data_status")) or "unknown", nullable(r.get("tag_file")), integer(r.get("tag_line")))
                for r in records]
    finally:
        handle.close()
    connection.executemany(sql, rows)


def insert_gene_pairs(connection, path, run_id):
    entity_sql = "INSERT OR IGNORE INTO gene_pair VALUES (?,?,?,?,?,?,?)"
    call_sql = "INSERT INTO gene_pair_sample_call VALUES (?,?,?,?,?,?,?,?,?,?)"
    entities, calls = [], []
    handle, records = reader(path)
    try:
        for r in records:
            feature_id = clean(r["feature_id"])
            entities.append((feature_id, clean(r["fusion_name"]), clean(r["left_gene"]),
                             clean(r["right_gene"]), nullable(r.get("left_partner_class")),
                             nullable(r.get("right_partner_class")), nullable(r.get("fusion_rna_special_class"))))
            calls.append((run_id, clean(r["sample_id"]), feature_id, integer(r["sample_support_reads"]),
                          integer(r["sample_count"]), integer(r["cell_line_count"]),
                          clean(r["high_confidence_reason"]), integer(r["high_confidence_breakpoint_count"]),
                          integer(r["high_confidence_isoform_count"]), boolean(r["main_analysis_eligible_after_step01"])))
    finally:
        handle.close()
    connection.executemany(entity_sql, entities)
    connection.executemany(call_sql, calls)


def insert_breakpoints(connection, path, run_id):
    entity_sql = "INSERT OR IGNORE INTO breakpoint VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    call_sql = "INSERT INTO breakpoint_sample_call VALUES (?,?,?,?,?,?,?,?,?,?)"
    entities, calls = [], []
    handle, records = reader(path)
    try:
        for r in records:
            feature_id = clean(r["feature_id"])
            gene_pair_id = f"{clean(r['left_gene'])}|{clean(r['right_gene'])}"
            lc, lp, ls, rc, rp, rs = breakpoint_parts(feature_id)
            entities.append((feature_id, gene_pair_id, clean(r["fusion_name"]), clean(r["left_gene"]),
                             clean(r["right_gene"]), lc, lp, ls, rc, rp, rs,
                             nullable(r.get("left_partner_class")), nullable(r.get("right_partner_class")),
                             nullable(r.get("fusion_rna_special_class"))))
            calls.append((run_id, clean(r["sample_id"]), feature_id, integer(r["sample_support_reads"]),
                          integer(r["sample_count"]), integer(r["cell_line_count"]),
                          clean(r["high_confidence_reason"]), integer(r["high_confidence_isoform_count"]),
                          nullable(r.get("breakpoint_resolution_status")),
                          boolean(r["main_analysis_eligible_after_step01"])))
    finally:
        handle.close()
    connection.executemany(entity_sql, entities)
    connection.executemany(call_sql, calls)


def insert_isoforms(connection, path, run_id):
    entity_sql = "INSERT OR IGNORE INTO isoform VALUES (?,?,?,?,?,?,?,?,?,?,?)"
    call_sql = "INSERT INTO isoform_sample_call VALUES (?,?,?,?,?,?,?,?,?,?)"
    entities, calls = [], []
    handle, records = reader(path)
    try:
        for r in records:
            isoform_id = clean(r["feature_id"])
            entities.append((isoform_id, clean(r["breakpoint_id"]), clean(r["gene_pair_id"]),
                             clean(r["fusion_name"]), clean(r["left_gene"]), clean(r["right_gene"]),
                             clean(r["splice_type"]), nullable(r.get("internal_junction_chain")),
                             nullable(r.get("left_partner_class")), nullable(r.get("right_partner_class")),
                             nullable(r.get("fusion_rna_special_class"))))
            calls.append((run_id, clean(r["sample_id"]), isoform_id, integer(r["sample_support_reads"]),
                          integer(r["sample_count"]), integer(r["cell_line_count"]),
                          clean(r["high_confidence_reason"]), boolean(r["parent_breakpoint_high_confidence"]),
                          nullable(r.get("parent_breakpoint_resolution_status")),
                          boolean(r["main_analysis_eligible_after_step01"])))
    finally:
        handle.close()
    connection.executemany(entity_sql, entities)
    connection.executemany(call_sql, calls)


def insert_metrics(connection, path, run_id):
    handle, records = reader(path)
    try:
        connection.executemany("INSERT INTO run_metric VALUES (?,?,?)",
                               [(run_id, clean(r["metric"]), nullable(r.get("value"))) for r in records])
    finally:
        handle.close()


def insert_hotspots(connection, path, run_id):
    sql = "INSERT INTO hotspot_gene VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
    handle, records = reader(path)
    try:
        rows = []
        for r in records:
            rows.append((run_id, clean(r["gene"]), integer(r.get("sample_call_count")),
                         integer(r.get("support_read_sum")), integer(r.get("positive_sample_count")),
                         integer(r.get("partner_count")), integer(r.get("breakpoint_count")),
                         integer(r.get("project_count")), real(r.get("breakpoint_cluster_fraction")),
                         real(r.get("project_concentration")), real(r.get("normalized_partner_entropy")),
                         nullable(r.get("hotspot_level")), nullable(r.get("exclusion_reason"))))
    finally:
        handle.close()
    connection.executemany(sql, rows)


def insert_exclusions(connection, path, run_id, category):
    sql = """INSERT INTO excluded_call
             (run_id,sample_id,exclusion_category,nr_isoform_id,fusion_name,left_gene,right_gene,
              left_breakpoint,right_breakpoint,splice_type,support_read_count,internal_junction_chain,
              left_partner_class,right_partner_class,fusion_rna_special_class,exclusion_reason)
             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
    handle, records = reader(path)
    try:
        rows = [(run_id, nullable(r.get("sample_id")), category, nullable(r.get("nr_isoform_id")),
                 nullable(r.get("fusion_name")), nullable(r.get("left_gene")), nullable(r.get("right_gene")),
                 nullable(r.get("left_breakpoint")), nullable(r.get("right_breakpoint")), nullable(r.get("splice_type")),
                 integer(r.get("support_read_count")), nullable(r.get("internal_junction_chain")),
                 nullable(r.get("left_partner_class")), nullable(r.get("right_partner_class")),
                 nullable(r.get("fusion_rna_special_class")), nullable(r.get("artifact_exclusion_reason")))
                for r in records]
    finally:
        handle.close()
    connection.executemany(sql, rows)


def validate(connection, expected):
    checks = {}
    for table in ("sample", "gene_pair_sample_call", "breakpoint_sample_call", "isoform_sample_call"):
        checks[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    for table, count in expected.items():
        if checks[table] != count:
            raise RuntimeError(f"Row-count mismatch for {table}: database={checks[table]}, source={count}")
    foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_keys:
        raise RuntimeError(f"Foreign-key violations: {foreign_keys[:10]}")
    orphan_breakpoints = connection.execute(
        "SELECT COUNT(*) FROM breakpoint b LEFT JOIN gene_pair g ON g.gene_pair_id=b.gene_pair_id WHERE g.gene_pair_id IS NULL"
    ).fetchone()[0]
    orphan_isoforms = connection.execute(
        "SELECT COUNT(*) FROM isoform i LEFT JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id WHERE b.breakpoint_id IS NULL"
    ).fetchone()[0]
    if orphan_breakpoints or orphan_isoforms:
        raise RuntimeError(f"Hierarchy violations: breakpoint={orphan_breakpoints}, isoform={orphan_isoforms}")
    return checks


def count_rows(path):
    handle, records = reader(path)
    try:
        return sum(1 for _ in records)
    finally:
        handle.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project_root", nargs="?", default=Path(__file__).resolve().parents[3])
    parser.add_argument("--step01-dir", default="analysis_WithoutNormalSample/result/01.cancer167_recommended_ctat_ffpm0_plus_hc3")
    parser.add_argument("--metadata", default="analysis_WithoutNormalSample/result/00.cancer_samples/00_cancer_sample_metadata.tsv")
    parser.add_argument("--output", default="analysis/database/fusion_longread_core.sqlite")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    root = Path(args.project_root).resolve()
    source = (root / args.step01_dir).resolve()
    metadata = (root / args.metadata).resolve()
    output = (root / args.output).resolve()
    schema = Path(__file__).with_name("09_schema.sql")
    files = {
        "gene_pair": source / "01_high_confidence_gene_pair_sample_calls.tsv.gz",
        "breakpoint": source / "01_high_confidence_breakpoint_sample_calls.tsv.gz",
        "isoform": source / "01_high_confidence_isoform_sample_calls.tsv.gz",
        "status": source / "01_sample_inclusion_audit.tsv",
        "audit": source / "01_build_audit.tsv",
        "hotspot": source / "01_promiscuous_hotspot_gene_audit.tsv",
        "excluded_hotspot": source / "01_excluded_promiscuous_hotspot_calls.tsv.gz",
        "excluded_artifact": source / "01_excluded_double_ribosomal_or_pseudogene_calls.tsv.gz",
    }
    required = [metadata, schema, *files.values()]
    require_files(required)
    if output.exists() and not args.force:
        raise SystemExit(f"Output exists: {output}; use --force to replace this exact database")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    if temporary.exists():
        temporary.unlink()

    source_fingerprint = fingerprint([metadata, files["audit"], files["gene_pair"], files["breakpoint"], files["isoform"]])
    run_id = f"step01_{source_fingerprint[:16]}"
    expected = {
        "sample": count_rows(metadata),
        "gene_pair_sample_call": count_rows(files["gene_pair"]),
        "breakpoint_sample_call": count_rows(files["breakpoint"]),
        "isoform_sample_call": count_rows(files["isoform"]),
    }

    connection = sqlite3.connect(temporary)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(schema.read_text(encoding="utf-8"))
        created_at = datetime.now(timezone.utc).isoformat()
        with connection:
            connection.execute("INSERT INTO pipeline_run VALUES (?,?,?,?,?,?,?)", (
                run_id, created_at, str(source), str(metadata),
                "03_build_standardized_fusion_keys.py", SCHEMA_VERSION, source_fingerprint,
            ))
            insert_samples(connection, metadata)
            insert_provenance(connection, metadata, run_id, source_fingerprint, created_at)
            insert_run_status(connection, files["status"], run_id)
            insert_gene_pairs(connection, files["gene_pair"], run_id)
            insert_breakpoints(connection, files["breakpoint"], run_id)
            insert_isoforms(connection, files["isoform"], run_id)
            insert_metrics(connection, files["audit"], run_id)
            insert_hotspots(connection, files["hotspot"], run_id)
            insert_exclusions(connection, files["excluded_hotspot"], run_id, "promiscuous_hotspot")
            insert_exclusions(connection, files["excluded_artifact"], run_id, "artifact_partner_or_homology")
        checks = validate(connection, expected)
        connection.execute("ANALYZE")
        connection.execute("PRAGMA optimize")
        connection.commit()
    except Exception:
        connection.close()
        temporary.unlink(missing_ok=True)
        raise
    connection.close()
    if output.exists():
        output.unlink()
    temporary.replace(output)
    print(f"Created: {output}")
    print(f"Run ID: {run_id}")
    for table, count in checks.items():
        print(f"{table}: {count:,}")


if __name__ == "__main__":
    main()
