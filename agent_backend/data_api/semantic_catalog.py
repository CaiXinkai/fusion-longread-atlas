"""Versioned semantic catalog and validation contract for read-only query plans.

The catalog deliberately contains a small initial set of metrics.  A model may
refer only to these identifiers; SQL is compiled by the repository, never by a
model.  Keeping the contract here also makes validation errors stable enough
for a bounded plan-repair loop and for audit replay.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


SEMANTIC_CATALOG_VERSION = "2026-11-12.2"


@dataclass
class CatalogError(ValueError):
    code: str
    message: str
    step_id: str | None = None
    field: str | None = None
    allowed_values: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "step_id": self.step_id,
            "field": self.field,
            "allowed_values": list(self.allowed_values),
        }


# ``cross_sample_reproducibility`` is intentionally represented by the same
# count primitive as supporting_sample_count.  It is a repeat-observation
# signal, not an estimate of biological reproducibility or population
# prevalence.  The explicit definition prevents an LLM from silently turning
# it into a percentage with an arbitrary denominator.
METRICS: dict[str, dict[str, Any]] = {
    "distinct_entities": {
        "legacy": "count_entities",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct normalized entity identifiers in the selected represented cohort.",
        "unit": "entities",
    },
    "supporting_sample_count": {
        "legacy": "count_samples",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct represented sample identifiers supporting the entity.",
        "unit": "samples",
    },
    "supporting_cell_line_count": {
        "legacy": "count_cell_lines",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct non-empty cancer cell-line labels supporting the entity.",
        "unit": "cell_lines",
    },
    "cross_sample_reproducibility": {
        "legacy": "count_samples",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Count-based cross-sample repeat-observation signal: distinct represented supporting samples; not a prevalence or biological reproducibility estimate.",
        "unit": "supporting_samples",
    },
    "total_supporting_reads": {
        "legacy": "sum_supporting_reads",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Sum of recorded sample-level fusion supporting reads.",
        "unit": "reads",
    },
    "mean_reconstructed_ffpm": {
        "legacy": "mean_reconstructed_ffpm",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Mean reconstructed FFPM across evaluable represented sample calls; not TPM or FPKM.",
        "unit": "RECONSTRUCTED_FFPM",
    },
}

DIMENSIONS: dict[str, set[str]] = {
    "entity_id": {"gene_pair", "breakpoint", "isoform"},
    "cancer": {"gene_pair", "breakpoint", "isoform"},
    "cell_line": {"gene_pair", "breakpoint", "isoform"},
    "project": {"gene_pair", "breakpoint", "isoform"},
    "platform": {"gene_pair", "breakpoint", "isoform"},
    "cohort": {"gene_pair", "breakpoint", "isoform"},
    "splice_type": {"isoform"},
}


def catalog_document() -> dict[str, Any]:
    return {
        "version": SEMANTIC_CATALOG_VERSION,
        "entities": ["gene_pair", "breakpoint", "isoform"],
        "metrics": {
            name: {
                "entities": sorted(spec["entities"]),
                "definition": spec["definition"],
                "unit": spec["unit"],
            }
            for name, spec in METRICS.items()
        },
        "dimensions": {name: sorted(entities) for name, entities in DIMENSIONS.items()},
        "defaults": {
            "cohort": "No implicit cohort filter; the returned plan records every explicit filter.",
            "deduplication": "Distinct identifiers are used for entity, sample and cell-line count metrics.",
            "data_release": "current resolves to the concrete release at execution time and is recorded in the audit event.",
            "per_group_limit": "When present, returns the leading entities within each non-entity grouping rather than a global ranking.",
        },
    }


def validate_aggregate_plan(step: dict[str, Any]) -> dict[str, Any]:
    """Validate one initial Atlas aggregation step and return a normalized form."""
    step_id = str(step.get("id") or "")
    entity_level = str(step.get("entity_level") or "")
    if entity_level not in {"gene_pair", "breakpoint", "isoform"}:
        raise CatalogError(
            "UNSUPPORTED_ENTITY_LEVEL", "The entity level is not in the reviewed semantic catalog.",
            step_id, "entity_level", ("gene_pair", "breakpoint", "isoform"),
        )
    metrics = step.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        raise CatalogError("MISSING_METRIC", "At least one reviewed metric is required.", step_id, "metrics")
    if len(metrics) > 5 or len(set(metrics)) != len(metrics):
        raise CatalogError("INVALID_METRIC_LIST", "Metrics must be unique and contain at most five values.", step_id, "metrics")
    for metric in metrics:
        if metric not in METRICS:
            raise CatalogError(
                "UNSUPPORTED_METRIC", "The metric is not in the reviewed semantic catalog.",
                step_id, "metrics", tuple(sorted(METRICS)),
            )
        if entity_level not in METRICS[metric]["entities"]:
            raise CatalogError(
                "INVALID_METRIC_ENTITY_COMBINATION",
                f"Metric '{metric}' cannot be calculated for '{entity_level}'.",
                step_id, "metrics", tuple(sorted(METRICS[metric]["entities"])),
            )
    group_by = step.get("group_by", [])
    if not isinstance(group_by, list) or len(group_by) > 2 or len(set(group_by)) != len(group_by):
        raise CatalogError("INVALID_GROUP_BY", "group_by must contain up to two unique catalog dimensions.", step_id, "group_by")
    filters = step.get("filters", {})
    if not isinstance(filters, dict) or len(filters) > 6:
        raise CatalogError("INVALID_FILTERS", "filters must be an object with at most six catalog dimensions.", step_id, "filters")
    for dimension in [*group_by, *filters]:
        if dimension not in DIMENSIONS:
            raise CatalogError(
                "UNSUPPORTED_DIMENSION", "The dimension is not in the reviewed semantic catalog.",
                step_id, "group_by" if dimension in group_by else "filters", tuple(sorted(DIMENSIONS)),
            )
        if entity_level not in DIMENSIONS[dimension]:
            raise CatalogError(
                "INVALID_METRIC_FILTER_COMBINATION",
                f"Dimension '{dimension}' is unavailable for '{entity_level}'.",
                step_id, "group_by" if dimension in group_by else "filters",
                tuple(sorted(DIMENSIONS[dimension])),
            )
    limit = step.get("limit", 20)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise CatalogError("INVALID_LIMIT", "limit must be an integer from 1 to 100.", step_id, "limit")
    per_group_limit = step.get("per_group_limit")
    if per_group_limit is not None:
        if (
            not isinstance(per_group_limit, int)
            or isinstance(per_group_limit, bool)
            or not 1 <= per_group_limit <= 20
            or "entity_id" not in group_by
            or len(group_by) < 2
        ):
            raise CatalogError(
                "INVALID_PER_GROUP_LIMIT",
                "per_group_limit requires entity_id plus one grouping dimension and must be an integer from 1 to 20.",
                step_id, "per_group_limit", ("1..20 with group_by including entity_id",),
            )
    return {
        "id": step_id,
        "source": "atlas",
        "operation": "aggregate",
        "entity_level": entity_level,
        "group_by": group_by,
        "metrics": metrics,
        "filters": filters,
        "limit": limit,
        "per_group_limit": per_group_limit,
        "metric_definitions": {metric: METRICS[metric]["definition"] for metric in metrics},
    }
