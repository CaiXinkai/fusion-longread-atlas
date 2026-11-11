"""Small, explicit semantic catalog exposed to the SQL planner."""
from __future__ import annotations

SAFE_SCHEMA: dict[str, tuple[str, ...]] = {
    "sample": (
        "sample_id", "cohort", "cell_line", "cancer", "project", "platform",
        "total_reads", "mapped_reads", "mapping_rate", "alignment_qc_status",
    ),
    "gene_pair": (
        "gene_pair_id", "fusion_name", "left_gene", "right_gene",
        "left_partner_class", "right_partner_class", "fusion_rna_special_class",
    ),
    "breakpoint": (
        "breakpoint_id", "gene_pair_id", "fusion_name", "left_gene", "right_gene",
        "left_chromosome", "left_position", "left_strand", "right_chromosome",
        "right_position", "right_strand", "left_partner_class",
        "right_partner_class", "fusion_rna_special_class",
    ),
    "isoform": (
        "isoform_id", "breakpoint_id", "gene_pair_id", "fusion_name", "left_gene",
        "right_gene", "splice_type", "internal_junction_chain",
        "left_partner_class", "right_partner_class", "fusion_rna_special_class",
    ),
    "gene_pair_sample_call": (
        "run_id", "sample_id", "gene_pair_id", "sample_support_reads",
        "sample_count", "cell_line_count", "high_confidence_reason",
        "high_confidence_breakpoint_count", "high_confidence_isoform_count",
        "main_analysis_eligible",
    ),
    "breakpoint_sample_call": (
        "run_id", "sample_id", "breakpoint_id", "sample_support_reads",
        "sample_count", "cell_line_count", "high_confidence_reason",
        "high_confidence_isoform_count", "resolution_status", "main_analysis_eligible",
    ),
    "isoform_sample_call": (
        "run_id", "sample_id", "isoform_id", "sample_support_reads", "sample_count",
        "cell_line_count", "high_confidence_reason", "parent_breakpoint_high_confidence",
        "parent_breakpoint_resolution_status", "main_analysis_eligible",
    ),
    "isoform_normal_annotation": (
        "isoform_id", "normal_detected", "normal_match_level",
        "normal_gene_pair_detected", "normal_breakpoint_detected",
        "normal_chain_detected", "normal_sample_count", "normal_cell_type_count",
        "normal_total_support_reads", "annotation_method", "coordinate_tolerance_bp",
    ),
    "isoform_sequence": (
        "isoform_id", "sequence_id", "sample_id", "sequence_type", "sequence_class",
        "sequence_source", "support_reads", "breakpoint_offset",
        "breakpoint_mapping_method", "rna_junction_relationship",
        "orientation_normalized", "sequence_equivalence_class",
        "sequence_equivalence_group_size", "sequence_review_status",
    ),
    "pipeline_run": ("run_id", "created_at", "pipeline_name", "schema_version"),
    "annotation_source": (
        "source_id", "source_name", "source_version", "source_url",
        "source_license", "retrieved_at", "citation",
    ),
    "entity_annotation": (
        "annotation_id", "source_id", "entity_type", "entity_id",
        "annotation_type", "annotation_value", "evidence_level", "source_record_id",
    ),
    "v_evidence_graph_node": ("node_type", "node_id", "label"),
    "v_evidence_graph_edge": (
        "source_type", "source_id", "edge_type", "target_type", "target_id",
        "provenance", "source_id_ref",
    ),
    "v_gene_pair_evidence_summary": (
        "run_id", "gene_pair_id", "fusion_name", "observation_count",
        "cancer_sample_count", "cancer_cell_line_count", "cancer_type_count",
        "total_support_reads", "ffpm_evaluable_count", "max_reconstructed_ffpm",
        "mean_reconstructed_ffpm", "pooled_reconstructed_ffpm", "breakpoint_count",
        "isoform_count", "sequence_isoform_count", "normal_evidence_status",
        "observational_breadth", "evidence_completeness", "evidence_tier",
    ),
    "v_breakpoint_evidence_summary": (
        "run_id", "breakpoint_id", "gene_pair_id", "fusion_name", "observation_count",
        "cancer_sample_count", "cancer_cell_line_count", "cancer_type_count",
        "total_support_reads", "ffpm_evaluable_count", "max_reconstructed_ffpm",
        "mean_reconstructed_ffpm", "pooled_reconstructed_ffpm", "isoform_count",
        "sequence_isoform_count", "normal_evidence_status", "observational_breadth",
        "evidence_completeness", "evidence_tier",
    ),
    "v_isoform_evidence_summary": (
        "run_id", "isoform_id", "breakpoint_id", "gene_pair_id", "fusion_name",
        "splice_type", "observation_count", "cancer_sample_count",
        "cancer_cell_line_count", "cancer_type_count", "total_support_reads",
        "ffpm_evaluable_count", "max_reconstructed_ffpm", "mean_reconstructed_ffpm",
        "pooled_reconstructed_ffpm", "normal_evidence_status", "sequence_available",
        "observational_breadth", "evidence_completeness", "evidence_tier",
    ),
}

SEMANTIC_RULES = {
    "direction": "gene_pair.left_gene and right_gene preserve fusion direction",
    "reconstructed_ffpm": (
        "At an observation level, RECONSTRUCTED_FFPM = sample_support_reads * "
        "1000000.0 / mapped_reads when mapped_reads > 0. For pooled FFPM, sum "
        "eligible support reads and divide by summed eligible mapped reads. It is not TPM, FPKM, or absolute expression."
    ),
    "normal_evidence": (
        "normal_detected=1 is an exact isoform match. NOT_DETECTED means absent only "
        "from tested normal data and does not prove cancer specificity."
    ),
    "cohort": "Cancer and Normal are distinct sample cohorts; cancer-call rankings normally filter sample.cohort='Cancer'.",
    "confidence": "high-confidence detection is not pathogenicity, oncogenicity, or clinical actionability",
    "cell_line_normalization": "Common punctuation variants such as MCF7 and MCF-7 may be compared after lowercasing and removing hyphens/spaces.",
    "observational_evidence_tier": (
        "OBSERVATIONAL_TIER_A/B/C and OBSERVATIONAL_LIMITED summarize only represented "
        "context breadth and component completeness. They are not pathogenicity, oncogenicity, "
        "functional-validation, or clinical grades. Return component columns with every tier."
    ),
}

# This is deliberately smaller and more stable than the physical SQLite
# schema.  The model plans against these terms before it is ever shown a SQL
# compiler prompt; newly added tables therefore do not silently change query
# semantics.
TRUSTED_VIEWS = {
    "gene_pair_evidence": {
        "table": "v_gene_pair_evidence_summary",
        "entity_level": "gene_pair",
        "deduplication": "one directional gene_pair_id per release",
    },
    "breakpoint_evidence": {
        "table": "v_breakpoint_evidence_summary",
        "entity_level": "breakpoint",
        "deduplication": "one normalized breakpoint_id per release",
    },
    "isoform_evidence": {
        "table": "v_isoform_evidence_summary",
        "entity_level": "isoform",
        "deduplication": "one normalized isoform_id per release",
    },
    "cancer_observations": {
        "tables": ["sample", "gene_pair_sample_call", "breakpoint_sample_call", "isoform_sample_call"],
        "default_cohort": "Cancer",
        "deduplication": "distinct sample_id and entity identifier",
    },
}

METRIC_DEFINITIONS = {
    "count_entities": "COUNT(DISTINCT entity identifier) after the requested filters.",
    "count_samples": "COUNT(DISTINCT sample_id) after the requested filters.",
    "count_cell_lines": "COUNT(DISTINCT non-empty cell_line) after the requested filters.",
    "sum_supporting_reads": "SUM(sample_support_reads); read support is not expression.",
    "mean_reconstructed_ffpm": (
        "Mean of sample_support_reads * 1,000,000 / mapped_reads among rows with mapped_reads > 0; "
        "not TPM, FPKM or absolute expression."
    ),
}

STATISTICAL_FIELDS = {
    "gene_pair": {"cancer", "cell_line", "project", "platform", "cohort", "left_gene", "right_gene"},
    "breakpoint": {"cancer", "cell_line", "project", "platform", "cohort", "left_gene", "right_gene"},
    "isoform": {"cancer", "cell_line", "project", "platform", "cohort", "splice_type", "left_gene", "right_gene"},
}

DEFAULTS = {
    "observation_cohort": "Cancer",
    "entity_deduplication": "distinct normalized entity ID",
    "sample_deduplication": "distinct sample_id",
    "cell_line_deduplication": "distinct non-empty normalized cell_line",
}


def planner_catalog() -> dict:
    return {
        "dialect": "sqlite",
        "tables": {name: list(columns) for name, columns in SAFE_SCHEMA.items()},
        "relationships": [
            "gene_pair_sample_call.sample_id = sample.sample_id",
            "gene_pair_sample_call.gene_pair_id = gene_pair.gene_pair_id",
            "breakpoint_sample_call.sample_id = sample.sample_id",
            "breakpoint_sample_call.breakpoint_id = breakpoint.breakpoint_id",
            "isoform_sample_call.sample_id = sample.sample_id",
            "isoform_sample_call.isoform_id = isoform.isoform_id",
            "breakpoint.gene_pair_id = gene_pair.gene_pair_id",
            "isoform.breakpoint_id = breakpoint.breakpoint_id",
            "isoform.gene_pair_id = gene_pair.gene_pair_id",
            "isoform_normal_annotation.isoform_id = isoform.isoform_id",
            "isoform_sequence.isoform_id = isoform.isoform_id",
            "entity_annotation.source_id = annotation_source.source_id",
        ],
        "semantic_rules": SEMANTIC_RULES,
        "trusted_views": TRUSTED_VIEWS,
        "metric_definitions": METRIC_DEFINITIONS,
        "statistical_fields": {name: sorted(fields) for name, fields in STATISTICAL_FIELDS.items()},
        "defaults": DEFAULTS,
    }

