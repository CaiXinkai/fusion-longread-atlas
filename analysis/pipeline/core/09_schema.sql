PRAGMA foreign_keys = ON;

CREATE TABLE pipeline_run (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    source_directory TEXT NOT NULL,
    metadata_path TEXT NOT NULL,
    pipeline_name TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL UNIQUE
);

CREATE TABLE run_metric (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    metric TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (run_id, metric)
);

-- Stable sample metadata is deliberately separated from files and executions.
CREATE TABLE dataset_version (
    dataset_version_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    source_uri TEXT,
    source_fingerprint TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    UNIQUE (name, version)
);

CREATE TABLE workflow_execution (
    execution_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT REFERENCES sample(sample_id) ON DELETE CASCADE,
    workflow_name TEXT NOT NULL,
    workflow_version TEXT,
    started_at TEXT,
    completed_at TEXT,
    elapsed TEXT,
    status TEXT NOT NULL CHECK (status IN ('completed', 'failed', 'partial', 'unknown')),
    parameter_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE data_asset (
    asset_id INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_id TEXT REFERENCES sample(sample_id) ON DELETE CASCADE,
    dataset_version_id TEXT REFERENCES dataset_version(dataset_version_id),
    execution_id TEXT REFERENCES workflow_execution(execution_id) ON DELETE SET NULL,
    asset_role TEXT NOT NULL CHECK (asset_role IN (
        'input_fastq', 'output_bam', 'alignment_report', 'reference_index', 'other')),
    uri TEXT NOT NULL,
    size_text TEXT,
    checksum_sha256 TEXT,
    UNIQUE (sample_id, execution_id, asset_role, uri)
);

CREATE TABLE sample (
    sample_id TEXT PRIMARY KEY,
    cohort TEXT NOT NULL CHECK (cohort IN ('Cancer', 'Normal')),
    cell_line TEXT,
    cancer TEXT,
    project TEXT,
    platform TEXT,
    instrument TEXT,
    source_database TEXT,
    sex TEXT,
    selection_method TEXT,
    cellosaurus TEXT,
    total_reads INTEGER,
    mapped_reads INTEGER,
    mapping_rate REAL,
    bam_size TEXT,
    alignment_qc_status TEXT,
    alignment_qc_reason TEXT,
    alignment_report_found INTEGER CHECK (alignment_report_found IN (0, 1) OR alignment_report_found IS NULL),
    alignment_report_path TEXT,
    alignment_completed_at TEXT,
    alignment_elapsed TEXT,
    input_fastq TEXT,
    output_bam TEXT,
    reference_mmi TEXT
);

CREATE TABLE sample_run_status (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT NOT NULL REFERENCES sample(sample_id),
    included_in_step01 INTEGER NOT NULL CHECK (included_in_step01 IN (0, 1)),
    data_status TEXT NOT NULL,
    tag_file TEXT,
    tag_line INTEGER,
    PRIMARY KEY (run_id, sample_id)
);

CREATE TABLE gene_pair (
    gene_pair_id TEXT PRIMARY KEY,
    fusion_name TEXT NOT NULL,
    left_gene TEXT NOT NULL,
    right_gene TEXT NOT NULL,
    left_partner_class TEXT,
    right_partner_class TEXT,
    fusion_rna_special_class TEXT
);

CREATE TABLE breakpoint (
    breakpoint_id TEXT PRIMARY KEY,
    gene_pair_id TEXT NOT NULL REFERENCES gene_pair(gene_pair_id),
    fusion_name TEXT NOT NULL,
    left_gene TEXT NOT NULL,
    right_gene TEXT NOT NULL,
    left_chromosome TEXT,
    left_position INTEGER,
    left_strand TEXT CHECK (left_strand IN ('+', '-') OR left_strand IS NULL),
    right_chromosome TEXT,
    right_position INTEGER,
    right_strand TEXT CHECK (right_strand IN ('+', '-') OR right_strand IS NULL),
    left_partner_class TEXT,
    right_partner_class TEXT,
    fusion_rna_special_class TEXT
);

CREATE TABLE isoform (
    isoform_id TEXT PRIMARY KEY,
    breakpoint_id TEXT NOT NULL REFERENCES breakpoint(breakpoint_id),
    gene_pair_id TEXT NOT NULL REFERENCES gene_pair(gene_pair_id),
    fusion_name TEXT NOT NULL,
    left_gene TEXT NOT NULL,
    right_gene TEXT NOT NULL,
    splice_type TEXT NOT NULL,
    internal_junction_chain TEXT,
    left_partner_class TEXT,
    right_partner_class TEXT,
    fusion_rna_special_class TEXT
);

-- Long-read normal evidence is attached to the cancer-centred isoform
-- catalogue without adding normal-only isoforms to the primary hierarchy.
CREATE TABLE isoform_normal_annotation (
    isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
    normal_detected INTEGER NOT NULL CHECK (normal_detected IN (0, 1)),
    normal_match_level TEXT NOT NULL CHECK (normal_match_level IN (
        'GENE_PAIR_BREAKPOINT_CHAIN', 'GENE_PAIR_BREAKPOINT_ONLY',
        'GENE_PAIR_CHAIN_ONLY', 'GENE_PAIR_ONLY', 'NOT_DETECTED')),
    normal_gene_pair_detected INTEGER NOT NULL CHECK (normal_gene_pair_detected IN (0, 1)),
    normal_breakpoint_detected INTEGER NOT NULL CHECK (normal_breakpoint_detected IN (0, 1)),
    normal_chain_detected INTEGER NOT NULL CHECK (normal_chain_detected IN (0, 1)),
    normal_sample_count INTEGER NOT NULL CHECK (normal_sample_count >= 0),
    normal_cell_type_count INTEGER NOT NULL CHECK (normal_cell_type_count >= 0),
    normal_samples TEXT,
    normal_cell_types TEXT,
    normal_cancer_contexts TEXT,
    normal_total_support_reads INTEGER NOT NULL CHECK (normal_total_support_reads >= 0),
    normal_feature_ids TEXT,
    annotation_method TEXT NOT NULL,
    coordinate_tolerance_bp INTEGER NOT NULL CHECK (coordinate_tolerance_bp >= 0),
    annotated_at TEXT NOT NULL
);

CREATE TABLE isoform_normal_match_evidence (
    isoform_id TEXT NOT NULL REFERENCES isoform(isoform_id) ON DELETE CASCADE,
    normal_feature_id TEXT NOT NULL,
    left_breakpoint_offset_bp INTEGER NOT NULL,
    right_breakpoint_offset_bp INTEGER NOT NULL,
    chain_match_direction TEXT NOT NULL,
    chain_relation TEXT NOT NULL,
    chain_max_offset_bp INTEGER NOT NULL,
    matched_junction_count INTEGER NOT NULL,
    normal_samples TEXT,
    normal_cell_lines TEXT,
    normal_support_reads INTEGER,
    PRIMARY KEY (isoform_id, normal_feature_id)
);

CREATE TABLE gene_pair_sample_call (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT NOT NULL REFERENCES sample(sample_id),
    gene_pair_id TEXT NOT NULL REFERENCES gene_pair(gene_pair_id),
    sample_support_reads INTEGER NOT NULL CHECK (sample_support_reads >= 0),
    sample_count INTEGER NOT NULL CHECK (sample_count >= 1),
    cell_line_count INTEGER NOT NULL CHECK (cell_line_count >= 1),
    high_confidence_reason TEXT NOT NULL,
    high_confidence_breakpoint_count INTEGER NOT NULL CHECK (high_confidence_breakpoint_count >= 1),
    high_confidence_isoform_count INTEGER NOT NULL CHECK (high_confidence_isoform_count >= 1),
    main_analysis_eligible INTEGER NOT NULL CHECK (main_analysis_eligible IN (0, 1)),
    PRIMARY KEY (run_id, sample_id, gene_pair_id)
);

CREATE TABLE breakpoint_sample_call (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT NOT NULL REFERENCES sample(sample_id),
    breakpoint_id TEXT NOT NULL REFERENCES breakpoint(breakpoint_id),
    sample_support_reads INTEGER NOT NULL CHECK (sample_support_reads >= 0),
    sample_count INTEGER NOT NULL CHECK (sample_count >= 1),
    cell_line_count INTEGER NOT NULL CHECK (cell_line_count >= 1),
    high_confidence_reason TEXT NOT NULL,
    high_confidence_isoform_count INTEGER NOT NULL CHECK (high_confidence_isoform_count >= 1),
    resolution_status TEXT,
    main_analysis_eligible INTEGER NOT NULL CHECK (main_analysis_eligible IN (0, 1)),
    PRIMARY KEY (run_id, sample_id, breakpoint_id)
);

CREATE TABLE isoform_sample_call (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT NOT NULL REFERENCES sample(sample_id),
    isoform_id TEXT NOT NULL REFERENCES isoform(isoform_id),
    sample_support_reads INTEGER NOT NULL CHECK (sample_support_reads >= 0),
    sample_count INTEGER NOT NULL CHECK (sample_count >= 1),
    cell_line_count INTEGER NOT NULL CHECK (cell_line_count >= 1),
    high_confidence_reason TEXT NOT NULL,
    parent_breakpoint_high_confidence INTEGER NOT NULL CHECK (parent_breakpoint_high_confidence IN (0, 1)),
    parent_breakpoint_resolution_status TEXT,
    main_analysis_eligible INTEGER NOT NULL CHECK (main_analysis_eligible IN (0, 1)),
    PRIMARY KEY (run_id, sample_id, isoform_id)
);

CREATE TABLE sequence_object (
    sequence_id TEXT PRIMARY KEY,
    sequence_sha256 TEXT NOT NULL UNIQUE,
    sequence_length INTEGER NOT NULL CHECK (sequence_length >= 1),
    sequence TEXT NOT NULL
);

CREATE TABLE isoform_sequence (
    isoform_id TEXT PRIMARY KEY REFERENCES isoform(isoform_id) ON DELETE CASCADE,
    sequence_id TEXT NOT NULL REFERENCES sequence_object(sequence_id),
    sample_id TEXT REFERENCES sample(sample_id),
    nr_isoform_id TEXT,
    sequence_type TEXT NOT NULL CHECK (sequence_type IN ('REFERENCE_GUIDED_FULL_LENGTH', 'READ_DERIVED')),
    sequence_class TEXT NOT NULL,
    sequence_source TEXT NOT NULL,
    support_reads INTEGER NOT NULL CHECK (support_reads >= 1),
    breakpoint_offset INTEGER,
    breakpoint_mapping_method TEXT NOT NULL,
    rna_fusion_junction TEXT,
    rna_junction_relationship TEXT,
    original_partner_order TEXT,
    orientation_normalized INTEGER CHECK (orientation_normalized IN (0, 1)),
    sequence_equivalence_class TEXT,
    sequence_equivalence_group_size INTEGER NOT NULL CHECK (sequence_equivalence_group_size >= 1),
    sequence_review_status TEXT,
    left_transcript_id TEXT,
    right_transcript_id TEXT,
    five_prime_completion TEXT,
    three_prime_completion TEXT,
    transcript_pair_selection_method TEXT,
    association_rule TEXT
);

CREATE TABLE hotspot_gene (
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    gene TEXT NOT NULL,
    sample_call_count INTEGER,
    support_read_sum INTEGER,
    positive_sample_count INTEGER,
    partner_count INTEGER,
    breakpoint_count INTEGER,
    project_count INTEGER,
    dominant_breakpoint_fraction REAL,
    dominant_project_fraction REAL,
    normalized_partner_entropy REAL,
    hotspot_level TEXT,
    exclusion_reason TEXT,
    PRIMARY KEY (run_id, gene)
);

CREATE TABLE excluded_call (
    excluded_call_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id) ON DELETE CASCADE,
    sample_id TEXT REFERENCES sample(sample_id),
    exclusion_category TEXT NOT NULL,
    nr_isoform_id TEXT,
    fusion_name TEXT,
    left_gene TEXT,
    right_gene TEXT,
    left_breakpoint TEXT,
    right_breakpoint TEXT,
    splice_type TEXT,
    support_read_count INTEGER,
    internal_junction_chain TEXT,
    left_partner_class TEXT,
    right_partner_class TEXT,
    fusion_rna_special_class TEXT,
    exclusion_reason TEXT
);

-- Versioned external annotations are optional and remain separate from locally
-- observed fusion evidence. Empty tables explicitly mean "not imported", not a
-- negative biological result.
CREATE TABLE annotation_source (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_version TEXT NOT NULL,
    source_url TEXT,
    source_license TEXT,
    retrieved_at TEXT NOT NULL,
    source_checksum_sha256 TEXT NOT NULL,
    citation TEXT,
    UNIQUE (source_name, source_version, source_checksum_sha256)
);

CREATE TABLE entity_annotation (
    annotation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL REFERENCES annotation_source(source_id),
    entity_type TEXT NOT NULL CHECK (entity_type IN ('gene','gene_pair','breakpoint','isoform')),
    entity_id TEXT NOT NULL,
    annotation_type TEXT NOT NULL,
    annotation_value TEXT NOT NULL,
    evidence_level TEXT NOT NULL CHECK (evidence_level IN ('CURATED','COMPUTATIONAL','REPORTED','UNKNOWN')),
    source_record_id TEXT,
    imported_at TEXT NOT NULL,
    UNIQUE (source_id, entity_type, entity_id, annotation_type, annotation_value, source_record_id)
);

-- Curated, source-versioned gene roles used by the public search interface.
-- A gene can carry several roles and every assignment retains its provenance.
CREATE TABLE gene_function_annotation (
    gene_symbol TEXT NOT NULL,
    function_type TEXT NOT NULL CHECK (function_type IN (
        'KINASE','TRANSCRIPTION_FACTOR','LNCRNA','TUMOR_SUPPRESSOR',
        'ONCOGENE','EPIGENETIC_MODIFIER')),
    source_id TEXT NOT NULL REFERENCES annotation_source(source_id),
    source_record_id TEXT,
    evidence_detail TEXT,
    imported_at TEXT NOT NULL,
    PRIMARY KEY (gene_symbol, function_type, source_id)
);

CREATE INDEX idx_sample_cohort_cancer ON sample(cohort, cancer);
CREATE INDEX idx_sample_cell_line ON sample(cell_line);
CREATE INDEX idx_data_asset_sample_role ON data_asset(sample_id, asset_role);
CREATE INDEX idx_workflow_execution_run ON workflow_execution(run_id, sample_id);
CREATE INDEX idx_gene_pair_genes ON gene_pair(left_gene, right_gene);
CREATE INDEX idx_breakpoint_gene_pair ON breakpoint(gene_pair_id);
CREATE INDEX idx_breakpoint_coordinates ON breakpoint(left_chromosome, left_position, right_chromosome, right_position);
CREATE INDEX idx_isoform_breakpoint ON isoform(breakpoint_id);
CREATE INDEX idx_isoform_gene_pair ON isoform(gene_pair_id);
CREATE INDEX idx_isoform_splice_type ON isoform(splice_type);
CREATE INDEX idx_isoform_normal_detected ON isoform_normal_annotation(normal_detected);
CREATE INDEX idx_isoform_normal_match_level ON isoform_normal_annotation(normal_match_level);
CREATE INDEX idx_gp_call_sample ON gene_pair_sample_call(sample_id);
CREATE INDEX idx_gp_call_gene_pair_sample ON gene_pair_sample_call(gene_pair_id, sample_id);
CREATE INDEX idx_bp_call_sample ON breakpoint_sample_call(sample_id);
CREATE INDEX idx_bp_call_breakpoint_sample ON breakpoint_sample_call(breakpoint_id, sample_id);
CREATE INDEX idx_iso_call_sample ON isoform_sample_call(sample_id);
CREATE INDEX idx_iso_call_isoform_sample ON isoform_sample_call(isoform_id, sample_id);
CREATE INDEX idx_isoform_sequence_sample ON isoform_sequence(sample_id);
CREATE INDEX idx_isoform_sequence_object ON isoform_sequence(sequence_id);
CREATE INDEX idx_excluded_call_sample ON excluded_call(sample_id);
CREATE INDEX idx_excluded_call_category ON excluded_call(exclusion_category);
CREATE INDEX idx_entity_annotation_entity ON entity_annotation(entity_type, entity_id);
CREATE INDEX idx_gene_function_type_symbol ON gene_function_annotation(function_type, gene_symbol);
CREATE INDEX idx_entity_annotation_source ON entity_annotation(source_id);

CREATE VIEW v_gene_pair_burden_by_sample AS
SELECT r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer,
       COUNT(c.gene_pair_id) AS gene_pair_count
FROM pipeline_run r
CROSS JOIN sample s
LEFT JOIN gene_pair_sample_call c ON c.run_id = r.run_id AND c.sample_id = s.sample_id
GROUP BY r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer;

CREATE VIEW v_breakpoint_burden_by_sample AS
SELECT r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer,
       COUNT(c.breakpoint_id) AS breakpoint_count
FROM pipeline_run r
CROSS JOIN sample s
LEFT JOIN breakpoint_sample_call c ON c.run_id = r.run_id AND c.sample_id = s.sample_id
GROUP BY r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer;

CREATE VIEW v_isoform_burden_by_sample AS
SELECT r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer,
       COUNT(c.isoform_id) AS isoform_count
FROM pipeline_run r
CROSS JOIN sample s
LEFT JOIN isoform_sample_call c ON c.run_id = r.run_id AND c.sample_id = s.sample_id
GROUP BY r.run_id, s.sample_id, s.cohort, s.cell_line, s.cancer;

CREATE VIEW v_isoform_observation AS
SELECT c.run_id, c.sample_id, s.cohort, s.cell_line, s.cancer, s.project, s.platform,
       i.isoform_id, i.breakpoint_id, i.gene_pair_id, i.fusion_name,
       i.left_gene, i.right_gene, i.splice_type, i.internal_junction_chain,
       c.sample_support_reads, c.sample_count, c.cell_line_count,
       c.high_confidence_reason, i.fusion_rna_special_class
FROM isoform_sample_call c
JOIN sample s ON s.sample_id = c.sample_id
JOIN isoform i ON i.isoform_id = c.isoform_id;

CREATE VIEW v_gene_pair_cohort_summary AS
SELECT c.run_id, c.gene_pair_id,
       COUNT(DISTINCT CASE WHEN s.cohort = 'Cancer' THEN c.sample_id END) AS cancer_sample_count,
       COUNT(DISTINCT CASE WHEN s.cohort = 'Normal' THEN c.sample_id END) AS normal_sample_count,
       COUNT(DISTINCT CASE WHEN s.cohort = 'Cancer' THEN s.cell_line END) AS cancer_cell_line_count,
       COUNT(DISTINCT CASE WHEN s.cohort = 'Normal' THEN s.cell_line END) AS normal_cell_line_count,
       SUM(CASE WHEN s.cohort = 'Cancer' THEN c.sample_support_reads ELSE 0 END) AS cancer_support_reads,
       SUM(CASE WHEN s.cohort = 'Normal' THEN c.sample_support_reads ELSE 0 END) AS normal_support_reads
FROM gene_pair_sample_call c
JOIN sample s ON s.sample_id = c.sample_id
GROUP BY c.run_id, c.gene_pair_id;

-- A missing exact normal match is not a biological negative.  This view uses
-- explicit, user-facing evidence states and keeps weaker related evidence.
CREATE VIEW v_isoform_normal_evidence AS
SELECT i.isoform_id, i.gene_pair_id, i.breakpoint_id,
       CASE
         WHEN n.isoform_id IS NULL THEN 'UNTESTED'
         WHEN n.normal_detected = 1 THEN 'DETECTED_EXACT_ISOFORM'
         WHEN n.normal_match_level <> 'NOT_DETECTED' THEN 'RELATED_EVIDENCE_ONLY'
         ELSE 'NOT_DETECTED_IN_TESTED_NORMAL_DATA'
       END AS evidence_status,
       COALESCE(n.normal_match_level, 'UNTESTED') AS match_level,
       n.normal_sample_count, n.normal_cell_type_count,
       n.normal_total_support_reads, n.annotation_method,
       n.coordinate_tolerance_bp, n.annotated_at
FROM isoform i
LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id;

-- Transparent, component-wise evidence summaries.  Tiers describe only the
-- breadth and completeness of observations in this database release; they are
-- not pathogenicity, oncogenicity, validation or clinical grades.
CREATE VIEW v_isoform_evidence_summary AS
WITH observation AS (
    SELECT c.run_id, c.isoform_id,
           COUNT(*) AS observation_count,
           COUNT(DISTINCT c.sample_id) AS cancer_sample_count,
           COUNT(DISTINCT NULLIF(trim(s.cell_line), '')) AS cancer_cell_line_count,
           COUNT(DISTINCT NULLIF(trim(s.cancer), '')) AS cancer_type_count,
           SUM(c.sample_support_reads) AS total_support_reads,
           SUM(CASE WHEN s.mapped_reads > 0 THEN 1 ELSE 0 END) AS ffpm_evaluable_count,
           MAX(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS max_reconstructed_ffpm,
           AVG(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS mean_reconstructed_ffpm,
           CASE WHEN SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END) > 0
                THEN SUM(CASE WHEN s.mapped_reads > 0 THEN c.sample_support_reads ELSE 0 END)
                     * 1000000.0 /
                     SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END)
                ELSE NULL END AS pooled_reconstructed_ffpm
    FROM isoform_sample_call c
    JOIN sample s ON s.sample_id=c.sample_id AND s.cohort='Cancer'
    GROUP BY c.run_id, c.isoform_id
), component AS (
    SELECT o.*, i.gene_pair_id, i.breakpoint_id, i.fusion_name, i.splice_type,
           n.evidence_status AS normal_evidence_status,
           CASE WHEN seq.isoform_id IS NULL THEN 0 ELSE 1 END AS sequence_available,
           CASE WHEN o.cancer_type_count >= 2 THEN 'BROAD_CANCER_CONTEXT'
                WHEN o.cancer_cell_line_count >= 2 THEN 'RECURRENT_CELL_LINE_CONTEXT'
                WHEN o.cancer_sample_count >= 2 THEN 'REPLICATED_SAMPLE_CONTEXT'
                ELSE 'SINGLE_SAMPLE_CONTEXT' END AS observational_breadth,
           CASE WHEN o.ffpm_evaluable_count=o.observation_count
                     AND seq.isoform_id IS NOT NULL
                     AND n.evidence_status<>'UNTESTED' THEN 'COMPLETE'
                WHEN o.ffpm_evaluable_count>0 OR seq.isoform_id IS NOT NULL THEN 'PARTIAL'
                ELSE 'LIMITED' END AS evidence_completeness
    FROM observation o
    JOIN isoform i ON i.isoform_id=o.isoform_id
    JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id
    LEFT JOIN isoform_sequence seq ON seq.isoform_id=i.isoform_id
)
SELECT *,
       CASE WHEN evidence_completeness<>'COMPLETE' THEN 'OBSERVATIONAL_LIMITED'
            WHEN observational_breadth='BROAD_CANCER_CONTEXT' THEN 'OBSERVATIONAL_TIER_A'
            WHEN observational_breadth IN ('RECURRENT_CELL_LINE_CONTEXT','REPLICATED_SAMPLE_CONTEXT')
                 THEN 'OBSERVATIONAL_TIER_B'
            ELSE 'OBSERVATIONAL_TIER_C' END AS evidence_tier
FROM component;

-- Lightweight evidence graph. Nodes and edges are relational views rather
-- than a second graph database, so every relation stays traceable to the
-- normalized core or a versioned external annotation source.
CREATE VIEW v_evidence_graph_node AS
SELECT 'gene' AS node_type, left_gene AS node_id, left_gene AS label FROM gene_pair
UNION
SELECT 'gene', right_gene, right_gene FROM gene_pair
UNION ALL
SELECT 'gene_pair', gene_pair_id, fusion_name FROM gene_pair
UNION ALL
SELECT 'breakpoint', breakpoint_id, fusion_name FROM breakpoint
UNION ALL
SELECT 'isoform', isoform_id, fusion_name FROM isoform
UNION
SELECT 'cancer', cancer, cancer FROM sample WHERE cohort='Cancer' AND COALESCE(cancer,'')<>''
UNION
SELECT 'cell_line', cell_line, cell_line FROM sample WHERE cohort='Cancer' AND COALESCE(cell_line,'')<>'';

CREATE VIEW v_evidence_graph_edge AS
SELECT 'gene_pair' AS source_type, gene_pair_id AS source_id,
       'HAS_LEFT_PARTNER' AS edge_type, 'gene' AS target_type, left_gene AS target_id,
       'core_hierarchy' AS provenance, NULL AS source_id_ref
FROM gene_pair
UNION ALL
SELECT 'gene_pair', gene_pair_id, 'HAS_RIGHT_PARTNER', 'gene', right_gene,
       'core_hierarchy', NULL FROM gene_pair
UNION ALL
SELECT 'gene_pair', gene_pair_id, 'HAS_BREAKPOINT', 'breakpoint', breakpoint_id,
       'core_hierarchy', NULL FROM breakpoint
UNION ALL
SELECT 'breakpoint', breakpoint_id, 'HAS_ISOFORM', 'isoform', isoform_id,
       'core_hierarchy', NULL FROM isoform
UNION
SELECT 'gene_pair', c.gene_pair_id, 'OBSERVED_IN_CANCER', 'cancer', s.cancer,
       'cancer_sample_observation', NULL
FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
WHERE s.cohort='Cancer' AND COALESCE(s.cancer,'')<>''
UNION
SELECT 'gene_pair', c.gene_pair_id, 'OBSERVED_IN_CELL_LINE', 'cell_line', s.cell_line,
       'cancer_sample_observation', NULL
FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
WHERE s.cohort='Cancer' AND COALESCE(s.cell_line,'')<>''
UNION ALL
SELECT entity_type, entity_id, 'HAS_EXTERNAL_ANNOTATION', 'annotation',
       CAST(annotation_id AS TEXT), 'external_annotation', source_id
FROM entity_annotation;

CREATE VIEW v_breakpoint_evidence_summary AS
WITH observation AS (
    SELECT c.run_id, c.breakpoint_id,
           COUNT(*) AS observation_count,
           COUNT(DISTINCT c.sample_id) AS cancer_sample_count,
           COUNT(DISTINCT NULLIF(trim(s.cell_line), '')) AS cancer_cell_line_count,
           COUNT(DISTINCT NULLIF(trim(s.cancer), '')) AS cancer_type_count,
           SUM(c.sample_support_reads) AS total_support_reads,
           SUM(CASE WHEN s.mapped_reads > 0 THEN 1 ELSE 0 END) AS ffpm_evaluable_count,
           MAX(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS max_reconstructed_ffpm,
           AVG(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS mean_reconstructed_ffpm,
           CASE WHEN SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END) > 0
                THEN SUM(CASE WHEN s.mapped_reads > 0 THEN c.sample_support_reads ELSE 0 END)
                     * 1000000.0 /
                     SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END)
                ELSE NULL END AS pooled_reconstructed_ffpm
    FROM breakpoint_sample_call c
    JOIN sample s ON s.sample_id=c.sample_id AND s.cohort='Cancer'
    GROUP BY c.run_id, c.breakpoint_id
), annotation AS (
    SELECT b.breakpoint_id, b.gene_pair_id, b.fusion_name,
           COUNT(i.isoform_id) AS isoform_count,
           SUM(CASE WHEN seq.isoform_id IS NOT NULL THEN 1 ELSE 0 END) AS sequence_isoform_count,
           CASE WHEN SUM(CASE WHEN n.evidence_status='DETECTED_EXACT_ISOFORM' THEN 1 ELSE 0 END)>0
                    THEN 'DETECTED_EXACT_ISOFORM'
                WHEN SUM(CASE WHEN n.evidence_status='RELATED_EVIDENCE_ONLY' THEN 1 ELSE 0 END)>0
                    THEN 'RELATED_EVIDENCE_ONLY'
                WHEN SUM(CASE WHEN n.evidence_status='NOT_DETECTED_IN_TESTED_NORMAL_DATA' THEN 1 ELSE 0 END)>0
                    THEN 'NOT_DETECTED_IN_TESTED_NORMAL_DATA'
                ELSE 'UNTESTED' END AS normal_evidence_status
    FROM breakpoint b
    LEFT JOIN isoform i ON i.breakpoint_id=b.breakpoint_id
    LEFT JOIN isoform_sequence seq ON seq.isoform_id=i.isoform_id
    LEFT JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id
    GROUP BY b.breakpoint_id, b.gene_pair_id, b.fusion_name
), component AS (
    SELECT o.*, a.gene_pair_id, a.fusion_name, a.isoform_count, a.sequence_isoform_count,
           a.normal_evidence_status,
           CASE WHEN o.cancer_type_count >= 2 THEN 'BROAD_CANCER_CONTEXT'
                WHEN o.cancer_cell_line_count >= 2 THEN 'RECURRENT_CELL_LINE_CONTEXT'
                WHEN o.cancer_sample_count >= 2 THEN 'REPLICATED_SAMPLE_CONTEXT'
                ELSE 'SINGLE_SAMPLE_CONTEXT' END AS observational_breadth,
           CASE WHEN o.ffpm_evaluable_count=o.observation_count
                     AND a.sequence_isoform_count=a.isoform_count AND a.isoform_count>0
                     AND a.normal_evidence_status<>'UNTESTED' THEN 'COMPLETE'
                WHEN o.ffpm_evaluable_count>0 OR a.sequence_isoform_count>0 THEN 'PARTIAL'
                ELSE 'LIMITED' END AS evidence_completeness
    FROM observation o JOIN annotation a ON a.breakpoint_id=o.breakpoint_id
)
SELECT *,
       CASE WHEN evidence_completeness<>'COMPLETE' THEN 'OBSERVATIONAL_LIMITED'
            WHEN observational_breadth='BROAD_CANCER_CONTEXT' THEN 'OBSERVATIONAL_TIER_A'
            WHEN observational_breadth IN ('RECURRENT_CELL_LINE_CONTEXT','REPLICATED_SAMPLE_CONTEXT')
                 THEN 'OBSERVATIONAL_TIER_B'
            ELSE 'OBSERVATIONAL_TIER_C' END AS evidence_tier
FROM component;

CREATE VIEW v_gene_pair_evidence_summary AS
WITH observation AS (
    SELECT c.run_id, c.gene_pair_id,
           COUNT(*) AS observation_count,
           COUNT(DISTINCT c.sample_id) AS cancer_sample_count,
           COUNT(DISTINCT NULLIF(trim(s.cell_line), '')) AS cancer_cell_line_count,
           COUNT(DISTINCT NULLIF(trim(s.cancer), '')) AS cancer_type_count,
           SUM(c.sample_support_reads) AS total_support_reads,
           SUM(CASE WHEN s.mapped_reads > 0 THEN 1 ELSE 0 END) AS ffpm_evaluable_count,
           MAX(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS max_reconstructed_ffpm,
           AVG(CASE WHEN s.mapped_reads > 0
               THEN c.sample_support_reads * 1000000.0 / s.mapped_reads END) AS mean_reconstructed_ffpm,
           CASE WHEN SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END) > 0
                THEN SUM(CASE WHEN s.mapped_reads > 0 THEN c.sample_support_reads ELSE 0 END)
                     * 1000000.0 /
                     SUM(CASE WHEN s.mapped_reads > 0 THEN s.mapped_reads ELSE 0 END)
                ELSE NULL END AS pooled_reconstructed_ffpm
    FROM gene_pair_sample_call c
    JOIN sample s ON s.sample_id=c.sample_id AND s.cohort='Cancer'
    GROUP BY c.run_id, c.gene_pair_id
), annotation AS (
    SELECT g.gene_pair_id, g.fusion_name,
           COUNT(DISTINCT b.breakpoint_id) AS breakpoint_count,
           COUNT(DISTINCT i.isoform_id) AS isoform_count,
           COUNT(DISTINCT seq.isoform_id) AS sequence_isoform_count,
           CASE WHEN SUM(CASE WHEN n.evidence_status='DETECTED_EXACT_ISOFORM' THEN 1 ELSE 0 END)>0
                    THEN 'DETECTED_EXACT_ISOFORM'
                WHEN SUM(CASE WHEN n.evidence_status='RELATED_EVIDENCE_ONLY' THEN 1 ELSE 0 END)>0
                    THEN 'RELATED_EVIDENCE_ONLY'
                WHEN SUM(CASE WHEN n.evidence_status='NOT_DETECTED_IN_TESTED_NORMAL_DATA' THEN 1 ELSE 0 END)>0
                    THEN 'NOT_DETECTED_IN_TESTED_NORMAL_DATA'
                ELSE 'UNTESTED' END AS normal_evidence_status
    FROM gene_pair g
    LEFT JOIN breakpoint b ON b.gene_pair_id=g.gene_pair_id
    LEFT JOIN isoform i ON i.gene_pair_id=g.gene_pair_id
    LEFT JOIN isoform_sequence seq ON seq.isoform_id=i.isoform_id
    LEFT JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id
    GROUP BY g.gene_pair_id, g.fusion_name
), component AS (
    SELECT o.*, a.fusion_name, a.breakpoint_count, a.isoform_count, a.sequence_isoform_count,
           a.normal_evidence_status,
           CASE WHEN o.cancer_type_count >= 2 THEN 'BROAD_CANCER_CONTEXT'
                WHEN o.cancer_cell_line_count >= 2 THEN 'RECURRENT_CELL_LINE_CONTEXT'
                WHEN o.cancer_sample_count >= 2 THEN 'REPLICATED_SAMPLE_CONTEXT'
                ELSE 'SINGLE_SAMPLE_CONTEXT' END AS observational_breadth,
           CASE WHEN o.ffpm_evaluable_count=o.observation_count
                     AND a.sequence_isoform_count=a.isoform_count AND a.isoform_count>0
                     AND a.normal_evidence_status<>'UNTESTED' THEN 'COMPLETE'
                WHEN o.ffpm_evaluable_count>0 OR a.sequence_isoform_count>0 THEN 'PARTIAL'
                ELSE 'LIMITED' END AS evidence_completeness
    FROM observation o JOIN annotation a ON a.gene_pair_id=o.gene_pair_id
)
SELECT *,
       CASE WHEN evidence_completeness<>'COMPLETE' THEN 'OBSERVATIONAL_LIMITED'
            WHEN observational_breadth='BROAD_CANCER_CONTEXT' THEN 'OBSERVATIONAL_TIER_A'
            WHEN observational_breadth IN ('RECURRENT_CELL_LINE_CONTEXT','REPLICATED_SAMPLE_CONTEXT')
                 THEN 'OBSERVATIONAL_TIER_B'
            ELSE 'OBSERVATIONAL_TIER_C' END AS evidence_tier
FROM component;
