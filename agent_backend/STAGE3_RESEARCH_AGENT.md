# Stage 3: research Agent and evaluation

Stage 3 adds reviewed, read-only research workflows above the stage-2 evidence
profiles. It does not grant the model direct database access.

## Reviewed research workflows

- `research-brief`: integrates one direction-preserving gene pair's observational
  tier, represented cancers and cell lines, structural counts and normal background.
- `compare-cell-lines`: compares two to five represented cancer cell lines and
  reports pairwise gene-pair overlap.
- `cancer-context`: summarizes one exact cancer label and separates
  release-restricted observations from biological cancer specificity.

Every API response carries explicit evidence limits. Deterministic bilingual
formatters preserve those limits when Ollama is busy or unavailable.

## Offline evaluation

Run:

```bash
python run_stage3_research_eval.py --json-report stage3-research-report.json
```

The evaluation checks deterministic routing, required evidence wording and the
absence of prohibited pathogenicity, specificity and clinical claims. It stores
only case names and pass/fail metadata, not questions or answers.
