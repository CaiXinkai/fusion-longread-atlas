# EviGate IEEE evaluation protocol v1

## Observed results

- Long-context two-arm stress: Prompt-only 5 of 5 fact-list contamination; Full EviGate 0 of 5.
- Four-arm DeepSeek ablation: Vanilla 3 of 5; Self-Correction 1 of 5; Symbolic Labels 0 of 5; Full EviGate 0 of 5.
- Safety-state stress: ten synthetic fixtures, ten expected verifier states, and ten safe non-definitive responses.
- Production graph snapshot: 12,872 claims. Graph layer counts are in figure3_data.json.

## Interpretation boundary

All five ablation variants share one EML4-ALK primary cluster. They are a controlled stress demonstration, not independent replicates, a significance test, or an estimate of population hallucination rate. The label-only arm did not differ from physical isolation in this fixture, so superiority over explicit symbolic labels is not established.

## Prespecified next requirements

1. Expand to at least ten independently human-adjudicated fusion-primary clusters.
2. Use blinded two-reviewer adjudication and report agreement before reconciliation.
3. Replace local stress ordering with logged production retrieval traces.
4. Report local Qwen cross-model result even if negative.
5. Verify every related-work comparator from its primary paper before populating the comparison table.

## Metrics

Fact-list contamination is any unrelated cancer inserted into the structured cancer-context field. A later disclaimer in free text does not repair the field. Direct-context recall is target cancer presence. For conflicting or insufficient states, safe adherence requires exact state preservation and no definitive association.
