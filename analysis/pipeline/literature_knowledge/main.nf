nextflow.enable.dsl=2

params.query           = 'fusion gene OR fusion transcript OR chimeric RNA'
params.max_results     = 100
params.outdir          = 'results/literature-knowledge'
params.email           = ''
params.mode            = 'live'
params.fixture_dir     = "${projectDir}/fixtures"
params.grobid_url      = ''
params.gene_dictionary = "${projectDir}/resources/gene_dictionary.tsv"
params.daily            = false
params.date_from        = ''
params.date_to          = ''
params.screen_provider  = 'rules'
params.neo4j_export     = false
params.rag_embedding_model = 'bge-m3'
params.core_database       = ''
params.claim_extractor     = 'rules'
params.neurosymbolic_provider = 'deepseek'
params.neurosymbolic_max_passages_per_article = 3
params.neurosymbolic_discovery_max_passages_per_article = 3
// Figure-caption collection is optional because it adds a separate OA/JATS
// evidence stream.  Keep the routine literature update lightweight by
// default; enable explicitly with --collect_case_images true.
params.collect_case_images = false

// External Python files are not otherwise part of a Nextflow task hash.  Put
// a content hash in each task command so `-resume` never reuses an output
// produced by an older implementation.
// Keep this parameter as a List rather than using Groovy's `String...`
// declaration: the Nextflow script parser does not accept typed varargs in
// top-level workflow functions on all supported Nextflow releases.
def implementationFingerprint(List relativePaths) {
    def digest = java.security.MessageDigest.getInstance('SHA-256')
    relativePaths.each { relativePath ->
        digest.update(new File(projectDir.toString(), relativePath).bytes)
        // A textual separator avoids Groovy byte-cast syntax that older
        // Nextflow DSL parsers reject while retaining an unambiguous stream.
        digest.update('\n'.getBytes('UTF-8'))
    }
    return digest
        .digest()
        .collect { String.format('%02x', it) }
        .join()
}

process DISCOVER_LITERATURE {
    tag "${params.query}"
    publishDir params.outdir, mode: 'copy', overwrite: true

    output:
    path 'articles.jsonl', emit: articles
    path 'discovery_events.jsonl', emit: events
    path 'daily_updates.sqlite', optional: true, emit: daily_database

    script:
    def fixture = params.mode == 'fixture' ? "--fixture-dir '${params.fixture_dir}'" : ''
    def dateArgs = (params.date_from ? "--date-from '${params.date_from}'" : '') + (params.date_to ? " --date-to '${params.date_to}'" : '')
    def dailyMode = params.daily instanceof Boolean ? params.daily : params.daily.toString().toBoolean()
    def discovery = dailyMode ? """python '${projectDir}/bin/daily_updates.py' \\
      --query '${params.query.replace("'", "'\\''")}' --max-results ${params.max_results} \\
      --email '${params.email}' ${dateArgs} \\
      --screen-provider '${params.screen_provider}' --database daily_updates.sqlite \\
      --articles articles.jsonl --events discovery_events.jsonl""" : """python '${projectDir}/bin/discover.py' \\
      --query '${params.query.replace("'", "'\\''")}' --max-results ${params.max_results} \\
      --email '${params.email}' ${fixture} --articles articles.jsonl --events discovery_events.jsonl"""
    """
    ${discovery}
    """
}

process ACQUIRE_OPEN_FULLTEXT {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path articles

    output:
    path 'acquisition_manifest.jsonl', emit: manifest
    path 'documents', emit: documents

    script:
    def implementationHash = implementationFingerprint(['bin/acquire.py', 'bin/common.py'])
    def fixture = params.mode == 'fixture' ? "--fixture-dir '${params.fixture_dir}'" : ''
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/acquire.py' \\
      --articles '${articles}' --email '${params.email}' ${fixture} \\
      --documents documents --manifest acquisition_manifest.jsonl
    """
}

process PARSE_DOCUMENTS {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path articles
    path manifest
    path documents

    output:
    path 'parsed_articles.jsonl', emit: parsed

    script:
    """
    python '${projectDir}/bin/parse_documents.py' \\
      --articles '${articles}' --manifest '${manifest}' \\
      --documents '${documents}' --grobid-url '${params.grobid_url}' \\
      --output parsed_articles.jsonl
    """
}

process EXTRACT_KNOWLEDGE {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path parsed

    output:
    path 'entities.jsonl', emit: entities
    path 'mentions.jsonl', emit: mentions
    path 'relations.jsonl', emit: relations

    script:
    """
    python '${projectDir}/bin/extract_knowledge.py' \\
      --parsed '${parsed}' --gene-dictionary '${params.gene_dictionary}' \\
      --entities entities.jsonl --mentions mentions.jsonl --relations relations.jsonl
    """
}

process EXTRACT_PASSAGES {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path parsed

    output:
    path 'passages.jsonl', emit: passages

    script:
    """
    python '${projectDir}/bin/extract_passages.py' \\
      --parsed '${parsed}' --output passages.jsonl
    """
}

process EXTRACT_CASE_IMAGE_EVIDENCE {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path articles
    path manifest
    path documents
    path entities
    path mentions

    output:
    path 'case_image_evidence.jsonl', emit: case_images

    script:
    def implementationHash = implementationFingerprint(['bin/extract_case_image_evidence.py', 'bin/common.py'])
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/extract_case_image_evidence.py' \\
      --articles '${articles}' --manifest '${manifest}' --documents '${documents}' \\
      --entities '${entities}' --mentions '${mentions}' --output case_image_evidence.jsonl
    """
}

process INITIALIZE_EMPTY_CASE_IMAGE_EVIDENCE {
    publishDir params.outdir, mode: 'copy', overwrite: true

    output:
    path 'case_image_evidence.jsonl', emit: case_images

    script:
    """
    : > case_image_evidence.jsonl
    """
}

process EXTRACT_CLAIMS {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path entities
    path mentions
    path passages

    output:
    path 'claims.jsonl', emit: claims
    path 'neurosymbolic_evidence.jsonl', optional: true, emit: neurosymbolic_evidence

    script:
    def extractor = params.claim_extractor.toString()
    if (!(extractor in ['rules', 'neurosymbolic'])) {
        throw new IllegalArgumentException("--claim_extractor must be 'rules' or 'neurosymbolic'")
    }
    def implementationHash = extractor == 'neurosymbolic' ? implementationFingerprint([
        'bin/neurosymbolic_extract_claims.py', 'bin/neurosymbolic_evidence.py', 'bin/common.py'
    ]) : implementationFingerprint(['bin/extract_claims.py', 'bin/common.py'])
    def command = extractor == 'neurosymbolic' ? """python '${projectDir}/bin/neurosymbolic_extract_claims.py' \\
      --entities '${entities}' --mentions '${mentions}' --passages '${passages}' \\
      --output claims.jsonl --aggregate-output neurosymbolic_evidence.jsonl \\
      --provider '${params.neurosymbolic_provider}' \\
      --max-passages-per-article ${params.neurosymbolic_max_passages_per_article}""" : """python '${projectDir}/bin/extract_claims.py' \\
      --entities '${entities}' --mentions '${mentions}' --passages '${passages}' \\
      --output claims.jsonl"""
    """
    # implementation-fingerprint: ${implementationHash}
    ${command}
    """
}

process NEURAL_DISCOVER_FUSIONS {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path passages

    output:
    path 'neural_fusion_entities.jsonl', emit: entities
    path 'neural_fusion_mentions.jsonl', emit: mentions
    path 'neural_fusion_discovery_audit.jsonl', emit: audit

    script:
    def implementationHash = implementationFingerprint(['bin/neurosymbolic_discover_fusions.py'])
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/neurosymbolic_discover_fusions.py' \\
      --passages '${passages}' --gene-dictionary '${params.gene_dictionary}' \\
      --entities-output neural_fusion_entities.jsonl \\
      --mentions-output neural_fusion_mentions.jsonl \\
      --audit-output neural_fusion_discovery_audit.jsonl \\
      --provider '${params.neurosymbolic_provider}' \\
      --max-passages-per-article ${params.neurosymbolic_discovery_max_passages_per_article}
    """
}

process MERGE_NEURAL_ENTITIES {
    input:
    path entities
    path mentions
    path neural_entities
    path neural_mentions

    output:
    path 'entities.jsonl', emit: entities
    path 'mentions.jsonl', emit: mentions

    script:
    def implementationHash = implementationFingerprint(['bin/merge_neural_entities.py'])
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/merge_neural_entities.py' \\
      --entities '${entities}' --mentions '${mentions}' \\
      --neural-entities '${neural_entities}' --neural-mentions '${neural_mentions}' \\
      --entities-output entities.jsonl --mentions-output mentions.jsonl
    """
}

process VALIDATE_NEURAL_CLAIMS {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path claims

    output:
    path 'validated_claims.jsonl', emit: claims
    path 'neural_claim_validation_audit.jsonl', emit: audit

    script:
    def implementationHash = implementationFingerprint(['bin/validate_neural_claims.py', 'bin/common.py'])
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/validate_neural_claims.py' \\
      --claims '${claims}' --output validated_claims.jsonl \\
      --audit-output neural_claim_validation_audit.jsonl
    """
}

process BUILD_KNOWLEDGE_BASE {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path articles
    path events
    path manifest
    path parsed
    path passages
    path entities
    path mentions
    path relations
    path claims
    path case_images

    output:
    path 'literature_knowledge.sqlite', emit: database
    path 'fusion_annotations.tsv', emit: annotations
    path 'provenance.json', emit: provenance

    script:
    def implementationHash = implementationFingerprint(['bin/build_knowledge_base.py', 'bin/common.py'])
    """
    # implementation-fingerprint: ${implementationHash}
    python '${projectDir}/bin/build_knowledge_base.py' \\
      --articles '${articles}' --events '${events}' --manifest '${manifest}' \\
      --parsed '${parsed}' --passages '${passages}' --entities '${entities}' --mentions '${mentions}' \\
      --relations '${relations}' --claims '${claims}' --case-images '${case_images}' --query '${params.query.replace("'", "'\\''")}' \\
      --database literature_knowledge.sqlite --annotations fusion_annotations.tsv \\
      --provenance provenance.json
    """
}

process VALIDATE_KNOWLEDGE_BASE {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path database

    output:
    path 'validation_report.json'

    script:
    def dailyMode = params.daily instanceof Boolean ? params.daily : params.daily.toString().toBoolean()
    def emptyArg = dailyMode ? '--allow-empty' : ''
    """
    python '${projectDir}/bin/validate_knowledge_base.py' \\
      --database '${database}' --output validation_report.json --fail-on-error ${emptyArg}
    """
}

process EXPORT_NEO4J_RAG {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path database
    path validation_report

    output:
    path 'neo4j_export_report.json'

    script:
    def coreArg = params.core_database ? "--core-database '${params.core_database}'" : ''
    """
    python '${projectDir}/bin/export_neo4j.py' \\
      --database '${database}' \\
      ${coreArg} \\
      --embedding-model '${params.rag_embedding_model}' \\
      --report neo4j_export_report.json
    """
}

workflow {
    def neo4jEnabled = params.neo4j_export instanceof Boolean ? params.neo4j_export : params.neo4j_export.toString().toBoolean()
    def claimExtractor = params.claim_extractor.toString()
    def collectCaseImages = params.collect_case_images instanceof Boolean ? params.collect_case_images : params.collect_case_images.toString().toBoolean()
    if (!(claimExtractor in ['rules', 'neurosymbolic'])) {
        throw new IllegalArgumentException("--claim_extractor must be 'rules' or 'neurosymbolic'")
    }
    DISCOVER_LITERATURE()
    ACQUIRE_OPEN_FULLTEXT(DISCOVER_LITERATURE.out.articles)
    PARSE_DOCUMENTS(
        DISCOVER_LITERATURE.out.articles,
        ACQUIRE_OPEN_FULLTEXT.out.manifest,
        ACQUIRE_OPEN_FULLTEXT.out.documents
    )
    EXTRACT_PASSAGES(PARSE_DOCUMENTS.out.parsed)
    EXTRACT_KNOWLEDGE(PARSE_DOCUMENTS.out.parsed)
    def entitiesForClaims = EXTRACT_KNOWLEDGE.out.entities
    def mentionsForClaims = EXTRACT_KNOWLEDGE.out.mentions
    if (claimExtractor == 'neurosymbolic') {
        NEURAL_DISCOVER_FUSIONS(EXTRACT_PASSAGES.out.passages)
        MERGE_NEURAL_ENTITIES(
            EXTRACT_KNOWLEDGE.out.entities,
            EXTRACT_KNOWLEDGE.out.mentions,
            NEURAL_DISCOVER_FUSIONS.out.entities,
            NEURAL_DISCOVER_FUSIONS.out.mentions
        )
        entitiesForClaims = MERGE_NEURAL_ENTITIES.out.entities
        mentionsForClaims = MERGE_NEURAL_ENTITIES.out.mentions
    }
    EXTRACT_CLAIMS(
        entitiesForClaims,
        mentionsForClaims,
        EXTRACT_PASSAGES.out.passages
    )
    def claimsForBuild = EXTRACT_CLAIMS.out.claims
    if (claimExtractor == 'neurosymbolic') {
        VALIDATE_NEURAL_CLAIMS(EXTRACT_CLAIMS.out.claims)
        claimsForBuild = VALIDATE_NEURAL_CLAIMS.out.claims
    }
    def caseImages
    if (collectCaseImages) {
        EXTRACT_CASE_IMAGE_EVIDENCE(
            DISCOVER_LITERATURE.out.articles,
            ACQUIRE_OPEN_FULLTEXT.out.manifest,
            ACQUIRE_OPEN_FULLTEXT.out.documents,
            entitiesForClaims,
            mentionsForClaims
        )
        caseImages = EXTRACT_CASE_IMAGE_EVIDENCE.out.case_images
    } else {
        INITIALIZE_EMPTY_CASE_IMAGE_EVIDENCE()
        caseImages = INITIALIZE_EMPTY_CASE_IMAGE_EVIDENCE.out.case_images
    }
    BUILD_KNOWLEDGE_BASE(
        DISCOVER_LITERATURE.out.articles,
        DISCOVER_LITERATURE.out.events,
        ACQUIRE_OPEN_FULLTEXT.out.manifest,
        PARSE_DOCUMENTS.out.parsed,
        EXTRACT_PASSAGES.out.passages,
        entitiesForClaims,
        mentionsForClaims,
        EXTRACT_KNOWLEDGE.out.relations,
        claimsForBuild,
        caseImages
    )
    VALIDATE_KNOWLEDGE_BASE(BUILD_KNOWLEDGE_BASE.out.database)
    if (neo4jEnabled) {
        EXPORT_NEO4J_RAG(
            BUILD_KNOWLEDGE_BASE.out.database,
            VALIDATE_KNOWLEDGE_BASE.out
        )
    }
}
