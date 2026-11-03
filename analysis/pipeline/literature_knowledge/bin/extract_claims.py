#!/usr/bin/env python3
"""Create conservative, reviewable claim candidates from extracted mentions.

This stage deliberately favours traceability over biological inference.  Every
claim keeps its source sentence and is marked CANDIDATE until a reviewer or a
separately versioned classifier promotes it.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from common import read_jsonl, stable_id, write_jsonl


NEGATION = re.compile(r"\b(no|not|neither|without|negative for|failed to detect|absence of)\b", re.I)
UNCERTAIN = re.compile(r"\b(may|might|could|possibly|suggests?|potential(?:ly)?|putative|candidate)\b", re.I)
FUNCTIONAL = re.compile(r"\b(knock(?:down|out)|overexpress|silenc|rescue|proliferation|migration|invasion|tumou?r growth|colony formation|functional assay)\w*", re.I)
THERAPY = re.compile(r"\b(response|resistan|sensitive|inhibitor|treatment|therapy|survival|prognos)\w*", re.I)
DETECTION = re.compile(r"\b(detect|confirm|identify|harbou?r|positive|present|express|fusion-positive)\w*", re.I)
METHOD = re.compile(r"\b(pcr|rt-?qpcr|fish|sequenc|rna-?seq|wes|wgs|assay|immunohistochemistry|molecular testing)\w*", re.I)
COMPUTATIONAL = re.compile(r"\b(predict|in silico|algorithm|pipeline|bioinformatic|computational)\w*", re.I)
BACKGROUND = re.compile(r"\b(known as|is a|has been reported|previous(?:ly)?|well-known|characterized by)\b", re.I)


def classify(sentence: str) -> tuple[str, str, str, str, str]:
    polarity = "NEGATED" if NEGATION.search(sentence) else "AFFIRMED"
    certainty = "UNCERTAIN" if UNCERTAIN.search(sentence) else "HIGH"
    if FUNCTIONAL.search(sentence):
        evidence_type = "FUNCTIONAL_ASSAY"
    elif THERAPY.search(sentence):
        evidence_type = "CLINICAL_ASSOCIATION"
    elif COMPUTATIONAL.search(sentence):
        evidence_type = "COMPUTATIONAL_PREDICTION"
    elif DETECTION.search(sentence):
        evidence_type = "SAMPLE_DETECTION"
    else:
        evidence_type = "LITERATURE_MENTION"
    if BACKGROUND.search(sentence) and evidence_type == "LITERATURE_MENTION":
        discourse_role = "BACKGROUND"
    elif METHOD.search(sentence) and evidence_type != "FUNCTIONAL_ASSAY":
        discourse_role = "METHOD"
    else:
        discourse_role = "AUTHOR_RESULT"
    predicate = {
        "FUNCTIONAL_ASSAY": "ASSOCIATED_WITH_FUNCTION",
        "CLINICAL_ASSOCIATION": "ASSOCIATED_WITH_CLINICAL_CONTEXT",
        "COMPUTATIONAL_PREDICTION": "PREDICTED_IN",
        "SAMPLE_DETECTION": "DETECTED_IN",
        "LITERATURE_MENTION": "MENTIONED_IN",
    }[evidence_type]
    return polarity, certainty, discourse_role, evidence_type, predicate


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--mentions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    entities = {row["entity_id"]: row for row in read_jsonl(args.entities)}
    claims = []
    for mention in read_jsonl(args.mentions):
        entity = entities.get(mention["entity_id"], {})
        if entity.get("entity_type") not in {"fusion", "fusion_rna"}:
            continue
        sentence = str(mention.get("sentence") or "").strip()
        polarity, certainty, role, evidence_type, predicate = classify(sentence)
        claims.append({
            "claim_id": stable_id("claim", mention["mention_id"], predicate, evidence_type),
            "article_id": mention["article_id"],
            "subject_type": entity.get("entity_type", "fusion"),
            "subject_id": entity.get("normalized_id") or entity.get("label") or mention["entity_id"],
            "predicate": predicate,
            "object_type": "context",
            "object_id": None,
            "object_text": None,
            "polarity": polarity,
            "certainty": certainty,
            "discourse_role": role,
            "evidence_type": evidence_type,
            "cancer_type": None,
            "cell_line": None,
            "sample_context": None,
            "assay_method": METHOD.search(sentence).group(0) if METHOD.search(sentence) else None,
            "validation_method": None,
            "section_name": mention.get("section"),
            "evidence_sentence": sentence,
            "evidence_paragraph": mention.get("paragraph"),
            "extractor_name": "fusion-claim-rules",
            "extractor_version": "1.0.0",
            "extractor_confidence": float(mention.get("confidence", 0.5)),
            "review_status": "CANDIDATE",
            "reviewer_comment": "Rule-derived candidate; verify against source before high-risk reuse.",
        })
    write_jsonl(args.output, claims)
    print(f"claims={len(claims)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
