---
{"name":"literature-understanding","version":"1.0.0","description":"Organize literature claims for one direction-preserving fusion into evidence groups, paragraph context, interpretation readiness and bounded consistency assessment.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature-understanding/{gene_pair_id}","timeout_seconds":30,"max_output_bytes":500000,"parameters":{"type":"object","properties":{"gene_pair_id":{"type":"string","minLength":3,"maxLength":120},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["gene_pair_id","limit"],"additionalProperties":false},"examples":[{"question":"综合解释 BCR-ABL1 的文献支持及一致性","arguments":{"gene_pair_id":"BCR|ABL1","limit":50}}],"evidence_boundaries":["Sentence-only candidates may be summarized as mentions but not interpreted as mechanisms.","Mechanism assessment requires paragraph context, study design, outcome and human review.","Consistency describes returned claims and is not a meta-analysis."]}
---
# Literature understanding

Retrieve typed claims with their paragraph context and readiness flags.  Group
detection, functional, clinical, computational and background evidence rather
than treating every mention as equivalent.  Never promote an unreviewed rule
candidate to a verified mechanism.
