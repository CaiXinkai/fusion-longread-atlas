# Pipeline migration baseline

The maintained production implementation is `analysis/pipeline/core/`, in
numeric execution order. Superseded implementations are retained only under
`analysis/pipeline/archive/` for provenance and are not imported or invoked by
production runners.

The schema authority is `core/09_schema.sql`; the build authority is
`core/09_build_fusion_database.py`. Files formerly located directly under
`analysis/database/` or `analysis/script/` are historical paths, not parallel
implementations. New changes must not recreate those duplicates.

The sole formal result root is `analysis/result/`. The former
`analysis_WithoutNormalSample/result/` path must not be recreated; only external
reference material may remain under `analysis_WithoutNormalSample/`.

Baseline schema version 1.2 introduces normalized dataset, workflow execution,
and data-asset provenance. A build is releasable only when its generated
database report passes integrity, foreign-key, hierarchy, and coverage gates,
and the query semantic tests in `agent_backend/` pass.
