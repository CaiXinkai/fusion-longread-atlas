---
{"name":"literature-research-brief","version":"1.0.0","description":"Build a bounded evidence brief that keeps Fusion Atlas observations separate from typed literature claim candidates before synthesizing their scope, agreement and limitations.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/research/gene-pairs/{gene_pair_id}/evidence-brief","timeout_seconds":70,"max_output_bytes":400000,"parameters":{"type":"object","properties":{"gene_pair_id":{"type":"string","minLength":3,"maxLength":120},"claim_limit":{"type":"integer","minimum":1,"maximum":100}},"required":["gene_pair_id","claim_limit"],"additionalProperties":false},"examples":[{"question":"综合说明BCR-ABL1目前有哪些研究支持","arguments":{"gene_pair_id":"BCR|ABL1","claim_limit":25}}],"evidence_boundaries":["Separate atlas observations from literature claims.","Report candidate classification and human-review status.","Describe conflicts and missing coverage instead of filling them with prior knowledge."]}
---
# Literature-aware research brief

Summarize only returned observations and claims. Preserve provenance and explain
which conclusions remain unavailable because the imported evidence is missing,
candidate-only, contradictory, or outside the current release.
