# Stage 4: versioned annotations and lightweight evidence graph

Schema 1.4 adds an extension layer while domain prediction is still pending.

## Scope

- `annotation_source` records source name, version, retrieval time, licence,
  citation and the SHA-256 of the imported TSV.
- `entity_annotation` stores typed annotations for genes, gene pairs,
  breakpoints and isoforms without changing core observations.
- `v_evidence_graph_node` and `v_evidence_graph_edge` expose a bounded
  fusion/isoform/cancer/cell-line graph.
- `graph-neighborhood` and `annotation-coverage` are reviewed read-only Skills.

The graph is an interpretive navigation layer, not a causal knowledge base.
Missing external or domain annotations mean `NOT_IMPORTED` or not represented,
never a biological negative.

## Import format

Copy `external_annotations.template.tsv` to `external_annotations.tsv`, add
reviewed records, and rebuild. Required fields are entity type/ID, annotation
type/value, evidence level and source record ID. The importer validates every
entity against the core database and rolls back the entire source on an error.

Domain results can later be imported with annotation types such as
`domain_retained`, `domain_disrupted` and `orf_prediction`, using evidence level
`COMPUTATIONAL` and a versioned source manifest.
