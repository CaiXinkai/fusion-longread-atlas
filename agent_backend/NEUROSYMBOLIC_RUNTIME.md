# Agent neural-symbolic evidence controls

The literature pipeline assigns every neural-symbolic Claim to a graph layer
before export to Neo4j.  The Agent enforces that decision instead of asking an
LLM to judge its own evidence quality.

- `PRIMARY_EVIDENCE` may support a direct scientific statement.
- `CONTEXT_EVIDENCE` is supplied only as background or a hypothesis.
- `AUDIT_ONLY` is retained in the graph/audit trail but removed before any
  planning or synthesis-model context is built.
- A Claim without a valid graph layer is automatically downgraded to
  `AUDIT_ONLY`; it cannot become eligible through a missing-field default.

When a retrieved passage contains an excluded Claim, its full raw paragraph is
not sent to the model. The runtime retains only exact `evidence_sentence`
text from eligible primary/context Claims in that passage. This prevents a
model from reconstructing a rejected relation from the original paragraph.

For graph-RAG turns, the runtime records an auditable bounded query plan with
only reviewed Atlas and graph-RAG Skills.  The model cannot generate SQL or
Cypher.  Retrieval carries graph-layer metadata from Neo4j, then the runtime
creates a deterministic evidence contract: layer counts, direct-conclusion
eligibility, and unresolved affirmed/negated primary-claim conflicts.

That contract is injected into planning and synthesis prompts and is appended
to the final response as a deterministic boundary.  A primary conflict is
shown as unresolved; it is never silently reconciled by the model.
