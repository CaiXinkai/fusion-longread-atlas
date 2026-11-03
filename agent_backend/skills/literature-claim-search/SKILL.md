---
{"name":"literature-claim-search","version":"1.0.0","description":"Retrieve reviewable, typed literature claim candidates for one direction-preserving fusion gene pair, separating background, methods, sample detection, functional, computational and clinical statements.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature-claims/{gene_pair_id}","timeout_seconds":30,"max_output_bytes":300000,"parameters":{"type":"object","properties":{"gene_pair_id":{"type":"string","minLength":3,"maxLength":120},"evidence_types":{"type":"string","maxLength":300},"polarity":{"type":["string","null"],"enum":["AFFIRMED","NEGATED",null]},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["gene_pair_id","evidence_types","polarity","limit"],"additionalProperties":false},"examples":[{"question":"BCR-ABL1有哪些样本检测和功能研究？","arguments":{"gene_pair_id":"BCR|ABL1","evidence_types":"SAMPLE_DETECTION,FUNCTIONAL_ASSAY","polarity":"AFFIRMED","limit":25}}],"evidence_boundaries":["Typed legacy claims are conservative candidates, not automatically verified assertions.","Preserve source sentence, DOI/PMID, review status and licence.","Do not merge background, methods, observations, functional assays or clinical associations."]}
---
# Literature claim search

Return typed source-grounded claim candidates. Keep each claim attached to its
source sentence and clearly state that rule-derived classifications require
review before functional, mechanistic or clinical reuse.
