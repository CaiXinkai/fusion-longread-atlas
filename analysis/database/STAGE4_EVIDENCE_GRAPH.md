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
  Gene-pair neighborhoods expand at most two hops to represented breakpoint and
  isoform children and return explicit nodes, edges, provenance, neighborhood
  annotations and observational summaries. Other entity types remain one hop;
  all responses retain a caller-supplied limit capped at 100 relationships.

The graph is an interpretive navigation layer, not a causal knowledge base.
Missing external or domain annotations mean `NOT_IMPORTED` or not represented,
never a biological negative.

The neighborhood response distinguishes five annotation states:

- `NOT_IMPORTED`: the release contains no external annotation records;
- `CENTER_ANNOTATED`: only the centre node has returned versioned annotations;
- `CENTER_AND_NEIGHBORHOOD_ANNOTATED`: the centre and at least one returned
  neighboring node have annotations;
- `NEIGHBORHOOD_ANNOTATED`: at least one returned node has annotations;
- `NO_ANNOTATION_IN_RETURNED_NEIGHBORHOOD`: annotations exist elsewhere in the
  database but not on the bounded nodes returned by this query.

`graph-neighborhood` is intended for relationship inspection. Use
`research-brief` when the user requests a narrative synthesis of observational,
structural, cancer-context and normal-background evidence.

## Import format

Copy `external_annotations.template.tsv` to `external_annotations.tsv`, add
reviewed records, and rebuild. Required fields are entity type/ID, annotation
type/value, evidence level and source record ID. The importer validates every
entity against the core database and rolls back the entire source on an error.

Domain results can later be imported with annotation types such as
`domain_retained`, `domain_disrupted` and `orf_prediction`, using evidence level
`COMPUTATIONAL` and a versioned source manifest.
