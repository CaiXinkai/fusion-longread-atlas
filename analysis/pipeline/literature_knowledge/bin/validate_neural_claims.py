#!/usr/bin/env python3
"""Apply ontology-level admission constraints to neural-symbolic claims.

This is a structural validator, not a biological keyword classifier.  The
neural model selects a relation and evidence type from the closed ontology; the
validator checks whether that combination is admissible in the requested graph
layer and preserves every rejected row in the audit output.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from common import read_jsonl, write_jsonl


# predicate -> permitted (evidence_type, assertion_status) combinations
PRIMARY_COMBINATIONS = {
    "DETECTED_IN": {("SAMPLE_DETECTION", "OBSERVED")},
    "ASSOCIATED_WITH_CLINICAL_CONTEXT": {
        ("COHORT_ASSOCIATION", "OBSERVED"),
        ("CLINICAL_ASSOCIATION", "OBSERVED"),
    },
    "ASSOCIATED_WITH_DRUG_RESPONSE": {("THERAPEUTIC_RESPONSE", "OBSERVED")},
    "ASSOCIATED_WITH_RESISTANCE": {("THERAPEUTIC_RESPONSE", "OBSERVED")},
    "ASSOCIATED_WITH_FUNCTION": {
        ("FUNCTIONAL_ASSAY", "OBSERVED"),
        ("MECHANISTIC_EVIDENCE", "OBSERVED"),
    },
    "ASSOCIATED_WITH_PATHWAY": {
        ("MECHANISTIC_EVIDENCE", "OBSERVED"),
        ("COMPUTATIONAL_PREDICTION", "OBSERVED"),
    },
}
CONTEXT_COMBINATIONS = {
    "MENTIONED_IN": {("LITERATURE_MENTION", "BACKGROUND")},
    "THERAPEUTIC_RELEVANCE_CANDIDATE": {("THERAPEUTIC_RESPONSE", "HYPOTHESIS")},
    "ASSOCIATED_WITH_PATHWAY": {("LITERATURE_MENTION", "BACKGROUND")},
    "ASSOCIATED_WITH_CLINICAL_CONTEXT": {
        ("CLINICAL_ASSOCIATION", "INTERPRETIVE"),
    },
}

# Compatibility only for source-grounded claims created before assertion_status
# became a required extraction field.  It uses the existing closed discourse
# ontology, never biological names or free-text keywords.
LEGACY_STATUS_BY_DISCOURSE_ROLE = {
    "AUTHOR_RESULT": "OBSERVED",
    "CITED_RESULT": "OBSERVED",
    "AUTHOR_CONCLUSION": "INTERPRETIVE",
    "BACKGROUND": "BACKGROUND",
    "HYPOTHESIS": "HYPOTHESIS",
}


def validate_claim(row: dict) -> tuple[dict, dict]:
    """Return a graph-layered Claim and a separate audit record."""
    predicate = str(row.get("predicate") or "")
    assertion_status = str(row.get("assertion_status") or "")
    inferred_legacy_status = False
    if not assertion_status:
        assertion_status = LEGACY_STATUS_BY_DISCOURSE_ROLE.get(
            str(row.get("discourse_role") or ""), ""
        )
        inferred_legacy_status = bool(assertion_status)
    pair = (str(row.get("evidence_type") or ""), assertion_status)
    if pair in PRIMARY_COMBINATIONS.get(predicate, set()):
        layer, state, code = "PRIMARY_EVIDENCE", "AUTO_GROUNDED", "ONTOLOGY_ADMITTED"
    elif pair in CONTEXT_COMBINATIONS.get(predicate, set()):
        layer, state, code = "CONTEXT_EVIDENCE", "AUTO_CONTEXTUAL", "ONTOLOGY_CONTEXT_ONLY"
    else:
        layer, state, code = "AUDIT_ONLY", "AUTO_INELIGIBLE", "INVALID_PREDICATE_EVIDENCE_COMBINATION"
    claim = dict(row)
    claim["assertion_status"] = assertion_status or None
    claim["graph_layer"] = layer
    claim["evidence_state"] = state
    codes = [code]
    if inferred_legacy_status:
        codes.append("ASSERTION_STATUS_INFERRED_FROM_DISCOURSE_ROLE")
    claim["validation_codes"] = json.dumps(codes, ensure_ascii=False)
    audit = {
        "claim_id": claim.get("claim_id"),
        "article_id": claim.get("article_id"),
        "subject_id": claim.get("subject_id"),
        "predicate": predicate,
        "evidence_type": pair[0],
        "assertion_status": assertion_status or None,
        "graph_layer": layer,
        "evidence_state": state,
        "validation_code": code,
        "inferred_legacy_status": inferred_legacy_status,
    }
    return claim, audit


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--claims", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-output", type=Path, required=True)
    args = parser.parse_args()
    validated = [validate_claim(row) for row in read_jsonl(args.claims)]
    claims = [claim for claim, _ in validated]
    audit = [record for _, record in validated]
    write_jsonl(args.output, claims)
    write_jsonl(args.audit_output, audit)
    layers: dict[str, int] = {}
    for row in claims:
        layers[row["graph_layer"]] = layers.get(row["graph_layer"], 0) + 1
    print(f"validated_claims={len(claims)} layers={json.dumps(layers, sort_keys=True)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
