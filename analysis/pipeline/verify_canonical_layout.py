#!/usr/bin/env python3
"""Fail when a second production pipeline appears outside the canonical core."""
from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "analysis" / "pipeline" / "core"
ARCHIVE = ROOT / "analysis" / "pipeline" / "archive"

# These paths were the former production locations. Keeping a second copy here
# makes it ambiguous which implementation builds a release.
FORBIDDEN_LEGACY_PATHS = (
    "analysis/database/build_fusion_database.py",
    "analysis/database/ensembl_retired_aliases.py",
    "analysis/database/export_public_site_data.py",
    "analysis/database/import_isoform_sequences.py",
    "analysis/database/rebuild_cancer167_database.ps1",
    "analysis/database/schema.sql",
    "analysis/script/01.build_standardized_fusion_keys.py",
    "analysis_WithoutNormalSample/script/05.link_hc_read_consensus.py",
    "analysis_WithoutNormalSample/script/build_fusion_isoform_sequences.py",
)

REQUIRED_CORE_FILES = (
    "03_build_standardized_fusion_keys.py",
    "09_build_fusion_database.py",
    "09_schema.sql",
    "10_import_isoform_sequences.py",
    "11_export_public_site_data.py",
    "15_import_normal_isoform_tags.py",
    "run_09_to_11_database.ps1",
)

PRODUCTION_DOCS = (
    ROOT / "README.md",
    ROOT / "analysis" / "database" / "README.md",
    ROOT / "analysis" / "database" / "DATABASE_DESIGN.md",
    ROOT / "analysis" / "pipeline" / "README.md",
    ROOT / "analysis" / "pipeline" / "MIGRATION_BASELINE.md",
)


def main() -> None:
    errors: list[str] = []
    for relative in FORBIDDEN_LEGACY_PATHS:
        if (ROOT / relative).exists():
            errors.append(f"legacy production duplicate exists: {relative}")
    for name in REQUIRED_CORE_FILES:
        if not (CORE / name).is_file():
            errors.append(f"canonical core file is missing: analysis/pipeline/core/{name}")

    # Production documentation may mention the archive as a concept, but must
    # never instruct users to execute a concrete archived file.
    archived_path = re.compile(r"analysis/pipeline/archive/[^\s)`]+")
    for path in PRODUCTION_DOCS:
        if not path.is_file():
            errors.append(f"production documentation is missing: {path.relative_to(ROOT)}")
            continue
        for match in archived_path.findall(path.read_text(encoding="utf-8")):
            errors.append(f"production documentation references archived code: {path.relative_to(ROOT)} -> {match}")

    if not ARCHIVE.is_dir():
        errors.append("archive directory is missing; historical code must not be mixed into core")
    if errors:
        raise SystemExit("Canonical-layout check failed:\n- " + "\n- ".join(errors))
    print("canonical production pipeline: analysis/pipeline/core (PASS)")


if __name__ == "__main__":
    main()
