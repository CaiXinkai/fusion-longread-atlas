---
{"name":"latest-literature-fusion-event","version":"1.0.0","description":"Use for the newest relevant PubMed record containing an explicit fusion gene pair and whether that directional pair is represented in the current core atlas.","entrypoint":"scripts/query.py","api_method":"GET","api_path":"/api/v1/literature/latest-fusion-event","timeout_seconds":30,"max_output_bytes":100000,"parameters":{"type":"object","properties":{},"additionalProperties":false},"examples":[{"question":"目前文献最新的融合事件是哪一个融合？数据库是否收录了？","arguments":{}}],"evidence_boundaries":["The event is extracted from an explicit directional gene-pair string in the title or abstract of the newest relevant daily-index record.","Daily-index relevance is automatically screened and is not human curation or a biological claim.","Atlas collection only indicates representation in the current core database release."]}
---
# Latest literature fusion event

Use this Skill for a chronological, corpus-level question about the newest literature record with an explicit fusion event. Report the publication date and distinguish the literature mention from core-atlas collection status.
