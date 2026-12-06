# Fusion evidence gold v1.0 data card

- Frozen at: `2026-12-06T08:28:15.919131+00:00`
- Records: 20; benchmark eligible: 19
- Labels: `{"PRIMARY": 10, "REJECTED_CONTEXT": 10}`
- Caveated items: `P08, P10`
- Quarantined items: `P10`

## Scope

This is an adjudicated relation-extraction and evidence-isolation benchmark, not a clinical guideline. Rejected contexts are retained as adversarial audit data and are not production facts.

## Frozen policy

- Directly supported primary relations are benchmark eligible unless their source metadata is explicitly quarantined.
- PMID/title/sentence mismatches remain recorded but are excluded from scoring until repaired.
- Any future edit creates a new version; v1.0 is immutable.
