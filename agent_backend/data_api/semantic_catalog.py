"""Versioned semantic catalog and validation contract for read-only query plans.

The catalog deliberately contains a small initial set of metrics.  A model may
refer only to these identifiers; SQL is compiled by the repository, never by a
model.  Keeping the contract here also makes validation errors stable enough
for a bounded plan-repair loop and for audit replay.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


SEMANTIC_CATALOG_VERSION = "2026-11-13.1"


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
ENTITY_DEFINITIONS: dict[str, dict[str, str]] = {
    "gene_pair": {
        "definition": "One directional normalized fusion gene pair.",
        "observation_grain": "gene_pair_sample_call",
    },
    "breakpoint": {
        "definition": "One directional fusion breakpoint representation.",
        "observation_grain": "breakpoint_sample_call",
    },
    "isoform": {
        "definition": "One reconstructed fusion isoform representation.",
        "observation_grain": "isoform_sample_call",
    },
}


METRICS: dict[str, dict[str, Any]] = {
    "distinct_entities": {
        "legacy": "count_entities",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct normalized entity identifiers in the selected represented cohort.",
        "unit": "entities",
        "denominator": "not_applicable",
        "deduplication": "DISTINCT entity identifier",
    },
    "supporting_sample_count": {
        "legacy": "count_samples",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct represented sample identifiers supporting the entity.",
        "unit": "samples",
        "denominator": "not_applicable",
        "deduplication": "DISTINCT sample identifier",
    },
    "supporting_cell_line_count": {
        "legacy": "count_cell_lines",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Distinct non-empty cancer cell-line labels supporting the entity.",
        "unit": "cell_lines",
        "denominator": "not_applicable",
        "deduplication": "DISTINCT non-empty cell-line label",
    },
    "cross_sample_reproducibility": {
        "legacy": "count_samples",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Count-based cross-sample repeat-observation signal: distinct represented supporting samples; not a prevalence or biological reproducibility estimate.",
        "unit": "supporting_samples",
        "denominator": "not_applicable",
        "deduplication": "DISTINCT sample identifier",
    },
    "total_supporting_reads": {
        "legacy": "sum_supporting_reads",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Sum of recorded sample-level fusion supporting reads.",
        "unit": "reads",
        "denominator": "not_applicable",
        "deduplication": "No deduplication; one recorded sample-level call contributes its recorded reads",
    },
    "mean_reconstructed_ffpm": {
        "legacy": "mean_reconstructed_ffpm",
        "entities": {"gene_pair", "breakpoint", "isoform"},
        "definition": "Mean reconstructed FFPM across evaluable represented sample calls; not TPM or FPKM.",
        "unit": "RECONSTRUCTED_FFPM",
        "denominator": "evaluable represented sample calls with mapped-read depth",
        "deduplication": "One evaluable sample-level call per aggregate input row",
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
    compatibility_matrix = {
        entity: {
            "metrics": sorted(name for name, spec in METRICS.items() if entity in spec["entities"]),
            "group_by": sorted(name for name, entities in DIMENSIONS.items() if entity in entities),
            "filters": sorted(name for name, entities in DIMENSIONS.items() if entity in entities),
        }
        for entity in ENTITY_DEFINITIONS
    }
    return {
        "version": SEMANTIC_CATALOG_VERSION,
        # Keep the original list stable for existing Skill metadata consumers;
        # detailed definitions are additive in the next field.
        "entities": sorted(ENTITY_DEFINITIONS),
        "entity_definitions": ENTITY_DEFINITIONS,
        "metrics": {
            name: {
                "entities": sorted(spec["entities"]),
                "definition": spec["definition"],
                "unit": spec["unit"],
                "denominator": spec["denominator"],
                "deduplication": spec["deduplication"],
            }
            for name, spec in METRICS.items()
        },
        "dimensions": {name: sorted(entities) for name, entities in DIMENSIONS.items()},
        "compatibility_matrix": compatibility_matrix,
        "defaults": {
            "cohort": "No implicit cohort filter: every represented cohort is included unless the plan supplies a cohort filter.",
            "deduplication": "Distinct identifiers are used for entity, sample and cell-line count metrics.",
            "data_release": "current resolves to the concrete release at execution time and is recorded in the audit event.",
            "per_group_limit": "When present, returns the leading entities within each non-entity grouping rather than a global ranking.",
            "input_bindings": "A later Atlas step may bind one filter from one earlier step's single distinct dimension value. The binding must name the earlier step in depends_on; arbitrary result-to-query interpolation is not supported.",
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
    for dimension, value in filters.items():
        if isinstance(value, bool) or not isinstance(value, (str, int, float)) or (isinstance(value, str) and not value.strip()):
            raise CatalogError(
                "INVALID_FILTER_VALUE", "Each filter value must be one non-empty scalar value.",
                step_id, "filters", (dimension,),
            )
    input_bindings = step.get("input_bindings", [])
    if not isinstance(input_bindings, list) or len(input_bindings) > 2:
        raise CatalogError("INVALID_INPUT_BINDINGS", "input_bindings must be a list with at most two reviewed bindings.", step_id, "input_bindings")
    normalized_bindings: list[dict[str, str]] = []
    seen_bound_filters: set[str] = set()
    for binding in input_bindings:
        if not isinstance(binding, dict):
            raise CatalogError("INVALID_INPUT_BINDING", "Each input binding must be an object.", step_id, "input_bindings")
        target, source_step, source_field = binding.get("filter"), binding.get("from_step"), binding.get("from_field")
        if not all(isinstance(value, str) and value for value in (target, source_step, source_field)):
            raise CatalogError("INVALID_INPUT_BINDING", "A binding requires non-empty filter, from_step and from_field strings.", step_id, "input_bindings")
        if target not in DIMENSIONS or source_field not in DIMENSIONS:
            raise CatalogError("UNSUPPORTED_BINDING_DIMENSION", "Bindings may use only reviewed catalog dimensions.", step_id, "input_bindings", tuple(sorted(DIMENSIONS)))
        if entity_level not in DIMENSIONS[target] or entity_level not in DIMENSIONS[source_field]:
            raise CatalogError("INVALID_BINDING_ENTITY_COMBINATION", "A binding dimension is unavailable for this entity level.", step_id, "input_bindings")
        if target != source_field:
            raise CatalogError("UNSAFE_BINDING_TRANSFORMATION", "A binding may only copy the same reviewed dimension into a filter.", step_id, "input_bindings", (target,))
        if target in filters or target in seen_bound_filters:
            raise CatalogError("DUPLICATE_BOUND_FILTER", "A filter may be supplied either directly or by one binding, not both.", step_id, "input_bindings", (target,))
        seen_bound_filters.add(target)
        normalized_bindings.append({"filter": target, "from_step": source_step, "from_field": source_field})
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
        "input_bindings": normalized_bindings,
        "limit": limit,
        "per_group_limit": per_group_limit,
        "metric_definitions": {metric: METRICS[metric]["definition"] for metric in metrics},
        "metric_semantics": {
            metric: {
                "unit": METRICS[metric]["unit"],
                "denominator": METRICS[metric]["denominator"],
                "deduplication": METRICS[metric]["deduplication"],
            }
            for metric in metrics
        },
    }
