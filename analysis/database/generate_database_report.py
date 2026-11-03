#!/usr/bin/env python3
"""Generate machine-readable and Markdown database/version quality reports."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


CORE_TABLES = (
    "sample", "gene_pair", "breakpoint", "isoform",
    "gene_pair_sample_call", "breakpoint_sample_call", "isoform_sample_call",
    "sequence_object", "isoform_sequence", "isoform_normal_annotation",
    "isoform_normal_match_evidence", "excluded_call",
    "annotation_source", "entity_annotation",
)

MODULE_DIRECTORY = Path(__file__).resolve().parent
EVIDENCE_CATALOG = MODULE_DIRECTORY / "evidence_catalog.json"


def load_local_module(name: str, path: Path):
    specification = importlib.util.spec_from_file_location(name, path)
    if specification is None or specification.loader is None:
        raise RuntimeError(f"Unable to load {path}")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def scalar(db: sqlite3.Connection, sql: str, parameters=()):
    return db.execute(sql, parameters).fetchone()[0]


def table_exists(db: sqlite3.Connection, name: str) -> bool:
    return bool(scalar(db, "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def build_report(database: Path) -> dict:
    uri = f"file:{database.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {table: scalar(db, f'SELECT COUNT(*) FROM "{table}"') for table in CORE_TABLES if table in existing}
        integrity = scalar(db, "PRAGMA integrity_check")
        foreign_key_violations = len(db.execute("PRAGMA foreign_key_check").fetchall())
        runs = [dict(zip(("run_id", "created_at", "schema_version", "source_fingerprint"), row))
                for row in db.execute("SELECT run_id,created_at,schema_version,source_fingerprint FROM pipeline_run ORDER BY created_at")]
        normal_states = {}
        if "isoform_normal_annotation" in existing:
            normal_states = {row[0]: row[1] for row in db.execute(
                "SELECT normal_match_level,COUNT(*) FROM isoform_normal_annotation GROUP BY normal_match_level")}
        quality = {
            "integrity_ok": integrity == "ok",
            "foreign_key_violations": foreign_key_violations,
            "orphan_breakpoints": scalar(db, "SELECT COUNT(*) FROM breakpoint b LEFT JOIN gene_pair g ON g.gene_pair_id=b.gene_pair_id WHERE g.gene_pair_id IS NULL"),
            "orphan_isoforms": scalar(db, "SELECT COUNT(*) FROM isoform i LEFT JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id WHERE b.breakpoint_id IS NULL"),
            "samples_without_run_status": scalar(db, "SELECT COUNT(*) FROM sample s WHERE NOT EXISTS (SELECT 1 FROM sample_run_status x WHERE x.sample_id=s.sample_id)"),
            "isoforms_without_sequence": scalar(db, "SELECT COUNT(*) FROM isoform i WHERE NOT EXISTS (SELECT 1 FROM isoform_sequence x WHERE x.isoform_id=i.isoform_id)") if "isoform_sequence" in existing else None,
            "provenance_schema_present": all(x in existing for x in ("dataset_version", "workflow_execution", "data_asset")),
        }
        if quality["provenance_schema_present"]:
            quality.update({
                "samples_without_workflow_execution": scalar(
                    db, "SELECT COUNT(*) FROM sample s WHERE NOT EXISTS "
                        "(SELECT 1 FROM workflow_execution w WHERE w.sample_id=s.sample_id)"),
                "workflow_executions_without_sample": scalar(
                    db, "SELECT COUNT(*) FROM workflow_execution WHERE sample_id IS NULL"),
                "normalized_data_assets": scalar(db, "SELECT COUNT(*) FROM data_asset"),
            })
    audit_module = load_local_module(
        "fusion_agent_database_audit", MODULE_DIRECTORY / "audit_agent_database.py"
    )
    agent_audit = audit_module.audit(database)
    catalog_module = load_local_module(
        "fusion_evidence_catalog_validator", MODULE_DIRECTORY / "validate_evidence_catalog.py"
    )
    catalog, catalog_errors = catalog_module.load_and_validate(EVIDENCE_CATALOG)
    passed = (quality["integrity_ok"] and foreign_key_violations == 0
              and quality["orphan_breakpoints"] == 0 and quality["orphan_isoforms"] == 0)
    if quality["provenance_schema_present"]:
        passed = (passed and quality["samples_without_workflow_execution"] == 0
                  and quality["workflow_executions_without_sample"] == 0)
    passed = passed and agent_audit["passed"] and not catalog_errors
    return {
        "report_format_version": "1.2.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": {"filename": database.name, "bytes": database.stat().st_size, "sha256": sha256(database)},
        "runs": runs,
        "counts": counts,
        "normal_match_levels": normal_states,
        "evidence_catalog": {
            "catalog_version": catalog.get("catalog_version"),
            "component_count": len(catalog.get("evidence_components", [])),
            "sha256": sha256(EVIDENCE_CATALOG),
            "validation_errors": catalog_errors,
        },
        "evidence_coverage": agent_audit["coverage"],
        "semantic_quality_checks": {
            key: value for key, value in agent_audit["checks"].items()
            if key not in quality
        },
        "quality": quality,
        "passed": passed,
    }


def markdown(report: dict) -> str:
    run_lines = [f"- `{x['run_id']}` — schema `{x['schema_version']}`, created `{x['created_at']}`"
                 for x in report["runs"]] or ["- No recorded runs"]
    count_lines = [f"| `{key}` | {value:,} |" for key, value in report["counts"].items()]
    quality_lines = [f"| `{key}` | `{value}` |" for key, value in report["quality"].items()]
    semantic_lines = [f"| `{key}` | `{value}` |"
                      for key, value in report["semantic_quality_checks"].items()]
    coverage_lines = []
    graph = report["evidence_coverage"].get("external_annotations_and_graph", {})
    for level, values in report["evidence_coverage"]["observations"].items():
        fraction = values["ffpm_reconstructable_fraction"]
        coverage = f"{fraction:.2%}" if fraction is not None else "N/A"
        coverage_lines.append(
            f"| `{level}` | {values['observation_count']:,} | "
            f"{values['ffpm_reconstructable_count']:,} | "
            f"{coverage} |"
        )
    return "\n".join([
        "# Database build report", "",
        f"Generated: `{report['generated_at']}`", "",
        f"Database SHA-256: `{report['database']['sha256']}`", "",
        "## Runs", "", *run_lines, "", "## Row counts", "",
        "| Table | Rows |", "|---|---:|", *count_lines, "",
        "## Quality gates", "", "| Check | Result |", "|---|---|", *quality_lines, "",
        "## Evidence semantics", "",
        f"Catalog version: `{report['evidence_catalog']['catalog_version']}`", "",
        f"Catalog SHA-256: `{report['evidence_catalog']['sha256']}`", "",
        f"Registered evidence components: `{report['evidence_catalog']['component_count']}`", "",
        "## Semantic quality gates", "", "| Check | Result |", "|---|---|", *semantic_lines, "",
        "## Reconstructed FFPM coverage", "",
        "| Entity level | Observations | Reconstructable | Coverage |",
        "|---|---:|---:|---:|", *coverage_lines, "",
        "## External annotations and evidence graph", "",
        f"- Annotation sources: `{graph.get('source_count', 0)}`",
        f"- Annotation records: `{graph.get('annotation_count', 0)}`",
        f"- Domain prediction status: `{graph.get('domain_prediction_status', 'NOT_IMPORTED')}`",
        f"- Graph nodes: `{graph.get('graph_node_count', 0):,}`",
        f"- Graph edges: `{graph.get('graph_edge_count', 0):,}`", "",
        f"Overall result: **{'PASS' if report['passed'] else 'FAIL'}**", "",
    ])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--fail-on-quality-error", action="store_true")
    args = parser.parse_args()
    report = build_report(args.database)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(markdown(report), encoding="utf-8")
    if args.fail_on_quality_error and not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
