#!/usr/bin/env python3
"""Audit a Fusion Atlas SQLite snapshot for safe read-only Agent use."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


MINIMUM_SCHEMA_VERSION = (1, 4, 0)
ALLOWED_COHORTS = {"Cancer", "Normal"}
ALLOWED_SPLICE_TYPES = {"ONLY_REF_SPLICE", "INCL_NON_REF_SPLICE"}
ALLOWED_NORMAL_STATES = {
    "DETECTED_EXACT_ISOFORM",
    "RELATED_EVIDENCE_ONLY",
    "NOT_DETECTED_IN_TESTED_NORMAL_DATA",
    "UNTESTED",
}

REQUIRED_TABLES = {
    "pipeline_run",
    "dataset_version",
    "workflow_execution",
    "data_asset",
    "sample",
    "sample_run_status",
    "gene_pair",
    "breakpoint",
    "isoform",
    "isoform_normal_annotation",
    "isoform_normal_match_evidence",
    "gene_pair_sample_call",
    "breakpoint_sample_call",
    "isoform_sample_call",
    "sequence_object",
    "isoform_sequence",
    "annotation_source",
    "entity_annotation",
}

REQUIRED_VIEWS = {
    "v_gene_pair_burden_by_sample",
    "v_breakpoint_burden_by_sample",
    "v_isoform_burden_by_sample",
    "v_isoform_observation",
    "v_gene_pair_cohort_summary",
    "v_isoform_normal_evidence",
    "v_gene_pair_evidence_summary",
    "v_breakpoint_evidence_summary",
    "v_isoform_evidence_summary",
    "v_evidence_graph_node",
    "v_evidence_graph_edge",
}

REQUIRED_INDEXES = {
    "idx_sample_cohort_cancer",
    "idx_sample_cell_line",
    "idx_gene_pair_genes",
    "idx_breakpoint_gene_pair",
    "idx_breakpoint_coordinates",
    "idx_isoform_breakpoint",
    "idx_isoform_gene_pair",
    "idx_isoform_splice_type",
    "idx_isoform_normal_detected",
    "idx_isoform_normal_match_level",
    "idx_gp_call_sample",
    "idx_bp_call_sample",
    "idx_iso_call_sample",
    "idx_entity_annotation_entity",
    "idx_entity_annotation_source",
}

# These fields may exist in normalized storage but must never be exposed through
# the Agent's public views or API responses.
SENSITIVE_COLUMNS = {
    "source_directory",
    "metadata_path",
    "alignment_report_path",
    "input_fastq",
    "output_bam",
    "reference_mmi",
    "uri",
    "parameter_json",
    "tag_file",
}


def version_tuple(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except ValueError:
        return ()


def names(db: sqlite3.Connection, object_type: str) -> set[str]:
    return {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type=?", (object_type,)
        )
    }


def columns(db: sqlite3.Connection, object_name: str) -> set[str]:
    escaped = object_name.replace('"', '""')
    return {row[1] for row in db.execute(f'PRAGMA table_info("{escaped}")')}


def scalar(db: sqlite3.Connection, sql: str, parameters: tuple[Any, ...] = ()) -> Any:
    return db.execute(sql, parameters).fetchone()[0]


def audit(database: Path) -> dict[str, Any]:
    if not database.is_file():
        raise FileNotFoundError(database)
    uri = f"file:{database.resolve().as_posix()}?mode=ro&immutable=1"
    # sqlite3.Connection's context manager commits/rolls back but does not close
    # the handle. closing() is required for reliable cleanup on Windows and on
    # fail-closed schema errors.
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        table_names = names(db, "table")
        view_names = names(db, "view")
        index_names = names(db, "index")
        missing_tables = sorted(REQUIRED_TABLES - table_names)
        missing_views = sorted(REQUIRED_VIEWS - view_names)
        missing_indexes = sorted(REQUIRED_INDEXES - index_names)

        view_columns = {view: sorted(columns(db, view)) for view in sorted(REQUIRED_VIEWS & view_names)}
        sensitive_view_columns = {
            view: sorted(set(cols) & SENSITIVE_COLUMNS)
            for view, cols in view_columns.items()
            if set(cols) & SENSITIVE_COLUMNS
        }

        run = db.execute(
            "SELECT run_id,created_at,schema_version,source_fingerprint "
            "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        current_version = run[2] if run else ""
        checks = {
            "integrity_ok": scalar(db, "PRAGMA integrity_check") == "ok",
            "foreign_key_violations": len(db.execute("PRAGMA foreign_key_check").fetchall()),
            "missing_tables": missing_tables,
            "missing_views": missing_views,
            "missing_indexes": missing_indexes,
            "sensitive_columns_in_public_views": sensitive_view_columns,
            "schema_version_supported": version_tuple(current_version) >= MINIMUM_SCHEMA_VERSION,
            "orphan_breakpoints": scalar(
                db,
                "SELECT COUNT(*) FROM breakpoint b LEFT JOIN gene_pair g "
                "ON g.gene_pair_id=b.gene_pair_id WHERE g.gene_pair_id IS NULL",
            ),
            "orphan_isoforms": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i LEFT JOIN breakpoint b "
                "ON b.breakpoint_id=i.breakpoint_id WHERE b.breakpoint_id IS NULL",
            ),
            "isoforms_without_normal_state": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i WHERE NOT EXISTS "
                "(SELECT 1 FROM v_isoform_normal_evidence n WHERE n.isoform_id=i.isoform_id)",
            ),
            "isoforms_without_sequence": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i WHERE NOT EXISTS "
                "(SELECT 1 FROM isoform_sequence s WHERE s.isoform_id=i.isoform_id)",
            ),
            # V4 deliberately retains high-confidence calls without a
            # read-supported reconstructed sequence.  Such records are valid
            # only when their explicit reconstruction-status annotation says
            # that a sequence is unavailable; an undocumented absence remains
            # a database error.
            "isoforms_without_sequence_undocumented": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i WHERE NOT EXISTS "
                "(SELECT 1 FROM isoform_sequence s WHERE s.isoform_id=i.isoform_id) "
                "AND NOT EXISTS (SELECT 1 FROM entity_annotation a "
                "WHERE a.source_id='v4_mature_fusion_isoform_reconstruction_2026_11_30' "
                "AND a.entity_type='isoform' AND a.entity_id=i.isoform_id "
                "AND a.annotation_type='mature_rna_sequence_status' "
                "AND a.annotation_value LIKE '%\"sequence_available\":false%')",
            ),
            "invalid_sample_cohorts": scalar(
                db,
                "SELECT COUNT(*) FROM sample WHERE cohort NOT IN ('Cancer','Normal')",
            ),
            "cancer_samples_without_cell_line": scalar(
                db,
                "SELECT COUNT(*) FROM sample WHERE cohort='Cancer' "
                "AND (cell_line IS NULL OR trim(cell_line)='')",
            ),
            "cancer_samples_without_cancer_label": scalar(
                db,
                "SELECT COUNT(*) FROM sample WHERE cohort='Cancer' "
                "AND (cancer IS NULL OR trim(cancer)='')",
            ),
            "invalid_mapping_rates": scalar(
                db,
                "SELECT COUNT(*) FROM sample WHERE mapping_rate IS NOT NULL "
                "AND (mapping_rate < 0 OR mapping_rate > 100)",
            ),
            "invalid_gene_pair_support_reads": scalar(
                db,
                "SELECT COUNT(*) FROM gene_pair_sample_call "
                "WHERE sample_support_reads IS NULL OR sample_support_reads < 1",
            ),
            "invalid_breakpoint_support_reads": scalar(
                db,
                "SELECT COUNT(*) FROM breakpoint_sample_call "
                "WHERE sample_support_reads IS NULL OR sample_support_reads < 1",
            ),
            "invalid_isoform_support_reads": scalar(
                db,
                "SELECT COUNT(*) FROM isoform_sample_call "
                "WHERE sample_support_reads IS NULL OR sample_support_reads < 1",
            ),
            "isoform_parent_gene_pair_mismatches": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i JOIN breakpoint b "
                "ON b.breakpoint_id=i.breakpoint_id "
                "WHERE i.gene_pair_id<>b.gene_pair_id",
            ),
            "breakpoint_identity_mismatches": scalar(
                db,
                "SELECT COUNT(*) FROM breakpoint b JOIN gene_pair g "
                "ON g.gene_pair_id=b.gene_pair_id "
                "WHERE b.left_gene<>g.left_gene OR b.right_gene<>g.right_gene "
                "OR b.fusion_name<>g.fusion_name",
            ),
            "isoform_identity_mismatches": scalar(
                db,
                "SELECT COUNT(*) FROM isoform i JOIN gene_pair g "
                "ON g.gene_pair_id=i.gene_pair_id "
                "WHERE i.left_gene<>g.left_gene OR i.right_gene<>g.right_gene "
                "OR i.fusion_name<>g.fusion_name",
            ),
            "unknown_splice_types": scalar(
                db,
                "SELECT COUNT(*) FROM isoform WHERE splice_type NOT IN "
                "('ONLY_REF_SPLICE','INCL_NON_REF_SPLICE')",
            ),
            "unknown_normal_evidence_states": scalar(
                db,
                "SELECT COUNT(*) FROM v_isoform_normal_evidence WHERE evidence_status NOT IN "
                "('DETECTED_EXACT_ISOFORM','RELATED_EVIDENCE_ONLY',"
                "'NOT_DETECTED_IN_TESTED_NORMAL_DATA','UNTESTED')",
            ),
            "invalid_evidence_tiers": sum(
                scalar(
                    db,
                    f"SELECT COUNT(*) FROM {view} WHERE evidence_tier NOT IN "
                    "('OBSERVATIONAL_TIER_A','OBSERVATIONAL_TIER_B',"
                    "'OBSERVATIONAL_TIER_C','OBSERVATIONAL_LIMITED')",
                )
                for view in (
                    "v_gene_pair_evidence_summary",
                    "v_breakpoint_evidence_summary",
                    "v_isoform_evidence_summary",
                )
            ),
            "orphan_entity_annotations": scalar(
                db,
                "SELECT COUNT(*) FROM entity_annotation a WHERE "
                "(a.entity_type='gene_pair' AND NOT EXISTS (SELECT 1 FROM gene_pair g WHERE g.gene_pair_id=a.entity_id)) OR "
                "(a.entity_type='breakpoint' AND NOT EXISTS (SELECT 1 FROM breakpoint b WHERE b.breakpoint_id=a.entity_id)) OR "
                "(a.entity_type='isoform' AND NOT EXISTS (SELECT 1 FROM isoform i WHERE i.isoform_id=a.entity_id)) OR "
                "(a.entity_type='gene' AND NOT EXISTS (SELECT 1 FROM gene_pair g WHERE g.left_gene=a.entity_id OR g.right_gene=a.entity_id))",
            ),
        }
        observation_coverage = {}
        for level, call_table in (
            ("gene_pair", "gene_pair_sample_call"),
            ("breakpoint", "breakpoint_sample_call"),
            ("isoform", "isoform_sample_call"),
        ):
            total, reconstructable = db.execute(
                f"SELECT COUNT(*), SUM(CASE WHEN s.mapped_reads > 0 THEN 1 ELSE 0 END) "
                f"FROM {call_table} c JOIN sample s ON s.sample_id=c.sample_id"
            ).fetchone()
            reconstructable = int(reconstructable or 0)
            observation_coverage[level] = {
                "observation_count": int(total),
                "ffpm_reconstructable_count": reconstructable,
                "ffpm_reconstructable_fraction": round(reconstructable / total, 6) if total else None,
            }
        sample_coverage = {
            "sample_count": scalar(db, "SELECT COUNT(*) FROM sample"),
            "mapped_reads_present": scalar(
                db, "SELECT COUNT(*) FROM sample WHERE mapped_reads IS NOT NULL"
            ),
            "mapping_rate_present": scalar(
                db, "SELECT COUNT(*) FROM sample WHERE mapping_rate IS NOT NULL"
            ),
        }
        annotation_coverage = {
            "source_count": scalar(db, "SELECT COUNT(*) FROM annotation_source"),
            "annotation_count": scalar(db, "SELECT COUNT(*) FROM entity_annotation"),
            "domain_annotation_count": scalar(
                db, "SELECT COUNT(*) FROM entity_annotation WHERE lower(annotation_type) LIKE 'domain%'"
            ),
            "graph_node_count": scalar(db, "SELECT COUNT(*) FROM v_evidence_graph_node"),
            "graph_edge_count": scalar(db, "SELECT COUNT(*) FROM v_evidence_graph_edge"),
        }
        annotation_coverage["domain_prediction_status"] = (
            "IMPORTED" if annotation_coverage["domain_annotation_count"] else "NOT_IMPORTED"
        )
        hard_zero_checks = (
            "foreign_key_violations",
            "orphan_breakpoints",
            "orphan_isoforms",
            "isoforms_without_normal_state",
            "isoforms_without_sequence_undocumented",
            "invalid_sample_cohorts",
            "cancer_samples_without_cell_line",
            "cancer_samples_without_cancer_label",
            "invalid_mapping_rates",
            "invalid_gene_pair_support_reads",
            "invalid_breakpoint_support_reads",
            "invalid_isoform_support_reads",
            "isoform_parent_gene_pair_mismatches",
            "breakpoint_identity_mismatches",
            "isoform_identity_mismatches",
            "unknown_splice_types",
            "unknown_normal_evidence_states",
            "invalid_evidence_tiers",
            "orphan_entity_annotations",
        )
        passed = (
            checks["integrity_ok"]
            and not missing_tables
            and not missing_views
            and not missing_indexes
            and not sensitive_view_columns
            and checks["schema_version_supported"]
            and all(checks[name] == 0 for name in hard_zero_checks)
        )
        counts = {
            table: scalar(db, f'SELECT COUNT(*) FROM "{table}"')
            for table in ("sample", "gene_pair", "breakpoint", "isoform")
        }
    return {
        "audit_format_version": "1.3.0",
        "database": database.name,
        "latest_run": {
            "run_id": run[0],
            "created_at": run[1],
            "schema_version": run[2],
            "source_fingerprint": run[3],
        } if run else None,
        "counts": counts,
        "checks": checks,
        "coverage": {
            "samples": sample_coverage,
            "observations": observation_coverage,
            "external_annotations_and_graph": annotation_coverage,
        },
        "view_columns": view_columns,
        "passed": bool(passed),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fail-on-error", action="store_true")
    args = parser.parse_args()
    result = audit(args.database)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    if args.fail_on_error and not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
