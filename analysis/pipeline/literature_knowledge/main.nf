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
    def discovery = params.daily ? """python '${projectDir}/bin/daily_updates.py' \\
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
    def fixture = params.mode == 'fixture' ? "--fixture-dir '${params.fixture_dir}'" : ''
    """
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

process EXTRACT_CLAIMS {
    publishDir params.outdir, mode: 'copy', overwrite: true

    input:
    path entities
    path mentions
    path passages

    output:
    path 'claims.jsonl', emit: claims

    script:
    """
    python '${projectDir}/bin/extract_claims.py' \\
      --entities '${entities}' --mentions '${mentions}' --passages '${passages}' \\
      --output claims.jsonl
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

    output:
    path 'literature_knowledge.sqlite', emit: database
    path 'fusion_annotations.tsv', emit: annotations
    path 'provenance.json', emit: provenance

    script:
    """
    python '${projectDir}/bin/build_knowledge_base.py' \\
      --articles '${articles}' --events '${events}' --manifest '${manifest}' \\
      --parsed '${parsed}' --passages '${passages}' --entities '${entities}' --mentions '${mentions}' \\
      --relations '${relations}' --claims '${claims}' --query '${params.query.replace("'", "'\\''")}' \\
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
    """
    python '${projectDir}/bin/validate_knowledge_base.py' \\
      --database '${database}' --output validation_report.json --fail-on-error
    """
}

workflow {
    DISCOVER_LITERATURE()
    ACQUIRE_OPEN_FULLTEXT(DISCOVER_LITERATURE.out.articles)
    PARSE_DOCUMENTS(
        DISCOVER_LITERATURE.out.articles,
        ACQUIRE_OPEN_FULLTEXT.out.manifest,
        ACQUIRE_OPEN_FULLTEXT.out.documents
    )
    EXTRACT_PASSAGES(PARSE_DOCUMENTS.out.parsed)
    EXTRACT_KNOWLEDGE(PARSE_DOCUMENTS.out.parsed)
    EXTRACT_CLAIMS(
        EXTRACT_KNOWLEDGE.out.entities,
        EXTRACT_KNOWLEDGE.out.mentions,
        EXTRACT_PASSAGES.out.passages
    )
    BUILD_KNOWLEDGE_BASE(
        DISCOVER_LITERATURE.out.articles,
        DISCOVER_LITERATURE.out.events,
        ACQUIRE_OPEN_FULLTEXT.out.manifest,
        PARSE_DOCUMENTS.out.parsed,
        EXTRACT_PASSAGES.out.passages,
        EXTRACT_KNOWLEDGE.out.entities,
        EXTRACT_KNOWLEDGE.out.mentions,
        EXTRACT_KNOWLEDGE.out.relations,
        EXTRACT_CLAIMS.out.claims
    )
    VALIDATE_KNOWLEDGE_BASE(BUILD_KNOWLEDGE_BASE.out.database)
}
