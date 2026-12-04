#!/usr/bin/env python3
"""Create conservative, reviewable claim candidates from extracted mentions.

This stage deliberately favours traceability over biological inference.  Every
claim keeps its source sentence and is marked CANDIDATE until a reviewer or a
separately versioned classifier promotes it.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from common import deduplicate_claims, read_jsonl, stable_id, write_jsonl
from context_admission import admit, find_candidates, load_terms, ontology_namespace


NEGATION = re.compile(r"\b(no|not|neither|without|negative for|failed to detect|absence of)\b", re.I)
UNCERTAIN = re.compile(r"\b(may|might|could|possibly|suggests?|potential(?:ly)?|putative|candidate)\b", re.I)
FUNCTIONAL = re.compile(r"\b(knock(?:down|out)|overexpress|silenc|rescue|proliferation|migration|invasion|tumou?r growth|colony formation|functional assay)\w*", re.I)
INTERVENTION = re.compile(r"\b(knock(?:down|out)|overexpress|silenc|deplet|inhibit|rescue|transfect|ectopic|crispr|sirna|shrna)\w*", re.I)
FUNCTIONAL_OUTCOME = re.compile(r"\b(proliferation|migration|invasion|apoptosis|viability|tumou?r growth|colony formation|transformation|signaling)\w*", re.I)
THERAPY = re.compile(r"\b(response|resistan|sensitive|inhibitor|treatment|therapy|survival|prognos)\w*", re.I)
DETECTION = re.compile(r"\b(detect|confirm|identify|harbou?r|positive|present|express|fusion-positive)\w*", re.I)
METHOD = re.compile(r"\b(pcr|rt-?qpcr|fish|sequenc|rna-?seq|wes|wgs|assay|immunohistochemistry|molecular testing)\w*", re.I)
COMPUTATIONAL = re.compile(r"\b(predict|in silico|algorithm|pipeline|bioinformatic|computational)\w*", re.I)
BACKGROUND = re.compile(r"\b(known as|is a|has been reported|previous(?:ly)?|well-known|characterized by)\b", re.I)
CITATION = re.compile(r"\[(?:\d+|\d+[–,-]\d+)\]|\bet al\.?,?\s*(?:19|20)\d{2}\b", re.I)
PATIENT_MODEL = re.compile(r"\b(patient|cohort|case|bone marrow|tumou?r sample|clinical specimen)\b", re.I)
CELL_MODEL = re.compile(
    r"\b(cell[- ]line|cultured cells?|in vitro|K562|HEK[- ]?293T?|Ba/F3|NIH[- ]?3T3|HeLa|Jurkat)\b", re.I
)
ANIMAL_MODEL = re.compile(r"\b(mouse|mice|xenograft|murine|animal model)\b", re.I)


def classify(sentence: str, section_type: str = "OTHER") -> tuple[str, str, str, str, str]:
    polarity = "NEGATED" if NEGATION.search(sentence) else "AFFIRMED"
    certainty = "UNCERTAIN" if UNCERTAIN.search(sentence) else "HIGH"
    # A functional claim requires both an intervention and a measured outcome.
    # Outcome words alone are common in introductions and must not be promoted.
    if INTERVENTION.search(sentence) and FUNCTIONAL_OUTCOME.search(sentence):
        evidence_type = "FUNCTIONAL_ASSAY"
    elif THERAPY.search(sentence):
        evidence_type = "CLINICAL_ASSOCIATION"
    elif COMPUTATIONAL.search(sentence):
        evidence_type = "COMPUTATIONAL_PREDICTION"
    elif DETECTION.search(sentence):
        evidence_type = "SAMPLE_DETECTION"
    else:
        evidence_type = "LITERATURE_MENTION"
    if section_type == "METHODS":
        discourse_role = "METHOD"
    elif section_type == "INTRODUCTION" or CITATION.search(sentence):
        discourse_role = "CITED_RESULT" if CITATION.search(sentence) else "BACKGROUND"
    elif section_type == "DISCUSSION":
        discourse_role = "AUTHOR_CONCLUSION"
    elif BACKGROUND.search(sentence) and evidence_type == "LITERATURE_MENTION":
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
    parser.add_argument("--passages", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--context-ontology", type=Path,
                        default=Path(__file__).resolve().parents[1] / "resources" / "context_ontology.tsv")
    parser.add_argument("--context-audit-output", type=Path,
                        help="Write every accepted/rejected structured-context candidate as JSONL.")
    args = parser.parse_args()

    entities = {row["entity_id"]: row for row in read_jsonl(args.entities)}
    passage_rows = read_jsonl(args.passages) if args.passages else []
    passages: dict[str, list[dict]] = {}
    for passage in passage_rows:
        passages.setdefault(passage["article_id"], []).append(passage)
    terms = load_terms(args.context_ontology)
    claims = []
    context_audit: list[dict] = []
    for mention in read_jsonl(args.mentions):
        entity = entities.get(mention["entity_id"], {})
        if entity.get("entity_type") not in {"fusion", "fusion_rna"}:
            continue
        sentence = str(mention.get("sentence") or "").strip()
        context = next((p for p in passages.get(mention["article_id"], []) if sentence and sentence in p.get("text", "")), {})
        section_kind = str(context.get("section_type") or "OTHER")
        polarity, certainty, role, evidence_type, predicate = classify(sentence, section_kind)
        if evidence_type == "FUNCTIONAL_ASSAY":
            strength = "DIRECT_EXPERIMENT_CANDIDATE"
        elif evidence_type == "SAMPLE_DETECTION":
            strength = "DIRECT_DETECTION_CANDIDATE"
        elif evidence_type in {"CLINICAL_ASSOCIATION", "COMPUTATIONAL_PREDICTION"}:
            strength = "ASSOCIATION_CANDIDATE"
        else:
            strength = "MENTION_ONLY"
        context_text = f"{sentence} {context.get('text') or ''}"
        model_system = "patient_or_cohort" if PATIENT_MODEL.search(context_text) else (
            "cell_line" if CELL_MODEL.search(context_text) else (
                "animal_model" if ANIMAL_MODEL.search(context_text) else None
            )
        )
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
            "passage_id": context.get("passage_id"),
            "section_name": context.get("section_name") or mention.get("section"),
            "evidence_sentence": sentence,
            "evidence_paragraph": context.get("text") or mention.get("paragraph"),
            "study_design": "intervention_experiment" if evidence_type == "FUNCTIONAL_ASSAY" else None,
            "model_system": model_system,
            "comparator": "reported_in_context" if re.search(r"\b(compared with|versus|vs\.?|control)\b", sentence, re.I) else None,
            "outcome": FUNCTIONAL_OUTCOME.search(sentence).group(0) if FUNCTIONAL_OUTCOME.search(sentence) else None,
            "evidence_strength": strength,
            "source_scope": context.get("source_scope") or "SENTENCE_ONLY",
            "context_quality": "PARAGRAPH_LINKED" if context else "SENTENCE_ONLY",
            "extractor_name": "fusion-claim-rules",
            "extractor_version": "2.1.0",
            "extractor_confidence": float(mention.get("confidence", 0.5)),
            "review_status": "CANDIDATE",
            "reviewer_comment": "Rule-derived candidate; verify against source before high-risk reuse.",
        })
        # Context entities require an exact, versioned ontology alias plus a
        # source span and assertion/scope gates.  They remain CANDIDATE records.
        surface = str(mention.get("surface_text") or entity.get("label") or "")
        fusion_match = re.search(re.escape(surface), sentence, re.I) if surface else None
        if fusion_match is None:
            normalized = str(entity.get("normalized_id") or "").replace("|", r"\W+")
            fusion_match = re.search(normalized, sentence, re.I) if normalized else None
        admitted, audit_rows = admit(
            sentence, fusion_match.start() if fusion_match else None,
            fusion_match.end() if fusion_match else None, find_candidates(sentence, terms),
        )
        for row in audit_rows:
            context_audit.append({"article_id": mention["article_id"], "mention_id": mention["mention_id"],
                                  "fusion_id": entity.get("normalized_id") or entity.get("label"), **row})
        for candidate in admitted:
            if candidate.term.entity_type == "disease":
                context_predicate = "DETECTED_IN" if evidence_type == "SAMPLE_DETECTION" else "ASSOCIATED_WITH_CLINICAL_CONTEXT"
                cancer_type = candidate.term.label
            elif candidate.term.entity_type == "pathway":
                context_predicate, cancer_type = "ASSOCIATED_WITH_PATHWAY", None
            else:
                context_predicate, cancer_type = "ASSOCIATED_WITH_DRUG_RESPONSE", None
            claims.append({
                "claim_id": stable_id("claim", mention["mention_id"], context_predicate, candidate.term.ontology_id,
                                      candidate.start, candidate.end),
                "article_id": mention["article_id"], "subject_type": entity.get("entity_type", "fusion"),
                "subject_id": entity.get("normalized_id") or entity.get("label") or mention["entity_id"],
                "predicate": context_predicate, "object_type": candidate.term.entity_type,
                "object_id": candidate.term.ontology_id, "object_text": candidate.term.label,
                "polarity": polarity, "certainty": certainty, "discourse_role": role,
                "evidence_type": evidence_type,
                "assertion_status": "OBSERVED" if polarity == "AFFIRMED" and certainty == "HIGH" else "INTERPRETIVE",
                "cancer_type": cancer_type, "cell_line": None, "sample_context": None,
                "assay_method": METHOD.search(sentence).group(0) if METHOD.search(sentence) else None,
                "validation_method": None, "passage_id": context.get("passage_id"),
                "section_name": context.get("section_name") or mention.get("section"),
                "evidence_sentence": sentence, "evidence_paragraph": context.get("text") or mention.get("paragraph"),
                "evidence_start": candidate.start, "evidence_end": candidate.end,
                "normalization_json": json.dumps({"namespace": ontology_namespace(candidate.term.ontology_id),
                                                   "id": candidate.term.ontology_id, "label": candidate.term.label},
                                                  ensure_ascii=False, sort_keys=True),
                "gating_codes": "SAME_SENTENCE_FUSION_GROUNDED", "study_design": None,
                "model_system": model_system, "comparator": None, "outcome": None,
                "evidence_strength": "ASSOCIATION_CANDIDATE",
                "source_scope": context.get("source_scope") or "SENTENCE_ONLY",
                "context_quality": "PARAGRAPH_LINKED" if context else "SENTENCE_ONLY",
                "extractor_name": "context-admission-rules", "extractor_version": "1.0.0",
                "extractor_confidence": candidate.confidence, "review_status": "CANDIDATE",
                "reviewer_comment": "Ontology-normalized context candidate accepted by offline assertion/scope gates; review before clinical reuse.",
                "graph_layer": "CONTEXT_EVIDENCE",
            })
    raw_count = len(claims)
    claims = deduplicate_claims(claims)
    write_jsonl(args.output, claims)
    if args.context_audit_output:
        write_jsonl(args.context_audit_output, context_audit)
    print(f"claims={len(claims)} deduplicated={raw_count-len(claims)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
