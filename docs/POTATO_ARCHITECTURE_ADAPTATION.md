# Potato/Hermes patterns adapted for PC-FRIA

This project borrows architecture ideas from the local `potato-agent-lite`
reference without importing PotatoOmics data, APIs or potato-specific query
code.

## Adapted patterns

- A domain-specific SOUL: answer first, natural language, explicit uncertainty.
- Reviewed Skills with bounded parameters and observable execution events.
- Source-separated synthesis: Atlas observations and literature evidence are
  retrieved independently before comparison.
- Study-level literature aggregation: Claim sentences sharing a DOI, PMID or
  source record are merged before evidence consistency is described.
- Fail-closed interpretation readiness: sentence-only candidates remain useful
  for discovery, while mechanism summaries require contextual and reviewed
  evidence.
- Reproducible literature processing under Nextflow, with parser/extractor
  versions, source licences and validation reports.

## Deliberately not copied

- Potato Knowledge Hub RAG and PlantScience.ai data.
- Potato gene identifiers, expression matrices and genome adapters.
- Potato web, user-management and deployment layers.
- Skill scripts that directly access potato-specific remote services.

PC-FRIA Skills continue to call the authenticated, read-only internal Data API;
they do not receive arbitrary SQL, shell, filesystem or network access.

## Attribution and licensing

The design review used `potato-agent-lite/soul_settings/SOUL.md`, the
`potato-knowledge-search` and `literature-review` Skill descriptions, and the
independent `gene_function_prediction` workflow as architectural references.
No PotatoOmics database content was copied. Any future source-code reuse must
be reviewed per file/directory and preserve its applicable licence and
attribution; an MIT licence in a bundled Hermes component must not be assumed
to cover unrelated data or assets.
