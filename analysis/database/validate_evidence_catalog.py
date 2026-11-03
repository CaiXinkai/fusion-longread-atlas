#!/usr/bin/env python3
"""Validate the machine-readable PC-FRIA evidence semantics catalog."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


REQUIRED_COMPONENT_FIELDS = {
    "evidence_id", "label", "entity_levels", "source", "value_type",
    "calculation", "missing_policy", "allowed_interpretation",
    "prohibited_interpretation",
}
ALLOWED_ENTITY_LEVELS = {"gene_pair", "breakpoint", "isoform", "sample"}


def validate(catalog: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not catalog.get("catalog_version"):
        errors.append("catalog_version is required")
    principles = catalog.get("principles")
    if not isinstance(principles, list) or not principles:
        errors.append("principles must be a non-empty list")
    components = catalog.get("evidence_components")
    if not isinstance(components, list) or not components:
        return errors + ["evidence_components must be a non-empty list"]

    seen: set[str] = set()
    for index, component in enumerate(components):
        prefix = f"evidence_components[{index}]"
        if not isinstance(component, dict):
            errors.append(f"{prefix} must be an object")
            continue
        missing = sorted(REQUIRED_COMPONENT_FIELDS - set(component))
        if missing:
            errors.append(f"{prefix} missing fields: {', '.join(missing)}")
        evidence_id = component.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            errors.append(f"{prefix}.evidence_id must be a non-empty string")
        elif evidence_id in seen:
            errors.append(f"duplicate evidence_id: {evidence_id}")
        else:
            seen.add(evidence_id)
        levels = component.get("entity_levels")
        if not isinstance(levels, list) or not levels:
            errors.append(f"{prefix}.entity_levels must be a non-empty list")
        elif unknown := sorted(set(levels) - ALLOWED_ENTITY_LEVELS):
            errors.append(f"{prefix}.entity_levels contains unknown values: {', '.join(unknown)}")
        for field in REQUIRED_COMPONENT_FIELDS - {"evidence_id", "entity_levels"}:
            if not isinstance(component.get(field), str) or not component.get(field, "").strip():
                errors.append(f"{prefix}.{field} must be a non-empty string")
    return errors


def load_and_validate(path: Path) -> tuple[dict[str, Any], list[str]]:
    catalog = json.loads(path.read_text(encoding="utf-8"))
    return catalog, validate(catalog)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", nargs="?", type=Path,
                        default=Path(__file__).with_name("evidence_catalog.json"))
    args = parser.parse_args()
    catalog, errors = load_and_validate(args.catalog)
    result = {
        "catalog": args.catalog.name,
        "catalog_version": catalog.get("catalog_version"),
        "component_count": len(catalog.get("evidence_components", [])),
        "errors": errors,
        "passed": not errors,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
