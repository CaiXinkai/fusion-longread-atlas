# Fusion Research Agent architecture

## Goal

The research runtime extends the reviewed single-Skill system without giving a
model raw database, filesystem, shell, or network access. It supports:

1. deterministic Skills for exact lookups and established rankings;
2. bounded multi-Skill research plans for cross-source synthesis;
3. declarative aggregates and an optional JSON-only analysis sandbox for
   questions whose grouping or calculation was not pre-written as a Skill.

## Evidence model

`LITERATURE_MENTION` remains a source mention. The literature pipeline also
creates `literature_claim` candidates with polarity, certainty, discourse role,
evidence type, source sentence, extractor version, confidence and review
status. Rule-derived candidates stay `CANDIDATE`; only `HUMAN_ACCEPT` rows may
be exported as curated `LITERATURE_CLAIM` annotations.

Atlas sample observations are not literature claims; background and methods
are not author results; detection is not a functional assay; functional
evidence is not automatically mechanistic, pathogenic or clinical; and missing
imported evidence is not a biological negative.

## Planning and execution

`research_planner.py` recognizes bounded synthesis questions for a normalized,
direction-preserving gene pair. A `ResearchPlan` contains at most four reviewed
Skill steps. `research_orchestrator.py` executes them through the fail-closed
`SkillExecutor`, retains each execution record, and builds a source-grounded
brief. The trace reports every tool instead of hiding the workflow.

Questions with a missing denominator are intercepted by
`clarification_for_question`, including an unscoped list of gene pairs or
“highest expression” without selecting reconstructed FFPM versus reads.

## Declarative analytics

`POST /api/v1/analytics/aggregate` accepts only reviewed entity levels,
dimensions, metrics, equality filters, at most two grouping dimensions and 100
rows. SQL is constructed from fixed server-side fragments. Client SQL,
identifiers, expressions and paths are never accepted. Responses include the
normalized plan and evidence limits.

## Optional analysis sandbox

`POST /api/v1/internal/analyze` is disabled by default. When
`ANALYSIS_SANDBOX_ENABLED=true`, it transforms at most 1 MB of supplied JSON
with AST-validated Python. Imports, file/network/process access, definitions,
exceptions and non-allowlisted calls are rejected. It uses a temporary
directory, `python -I`, a minimal environment, timeout and output limit, and
receives no database path or token.

## Evaluation gates

```bash
cd agent_backend
python evaluation/run_routing_eval.py
python -m unittest test_research_runtime data_api.test_api test_skill_llm
```

Production evaluation should expand the question set and measure routing,
query correctness, citation accuracy, claim-type accuracy, clarification
recall and unsupported-conclusion rate.

## Release workflow

1. run the literature fixture and all Agent tests;
2. rebuild the literature database at schema 0.2.0;
3. export and review `literature_claim` candidates;
4. import only `HUMAN_ACCEPT` claims under a new `source_id`;
5. validate integrity, foreign keys and missing gene pairs;
6. deploy Data API before Agent and verify `/api/ready`;
7. retain the previous database and release for rollback.
