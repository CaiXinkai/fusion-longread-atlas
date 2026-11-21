#!/usr/bin/env python3
"""Extract source-grounded literature claims with a neural-symbolic contract.

The neural provider supplies the semantic interpretation.  This command only
selects already-normalized fusion mentions as inputs, validates the returned
JSON contract, anchors every assertion to its source passage, and serialises
the result into the existing knowledge-base claim format.  It deliberately
does not fall back to the legacy keyword classifier when a model call fails.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "agent_backend"))

from skill_llm import DeepSeekClient, OllamaClient  # noqa: E402

from common import deduplicate_claims, read_jsonl, stable_id, write_jsonl  # noqa: E402
from neurosymbolic_evidence import (  # noqa: E402
    NeuralAssertion,
    NeuralSymbolicExtractor,
    aggregate_assertions,
)


def configured_client(provider: str):
    client = DeepSeekClient() if provider == "deepseek" else OllamaClient()
    # The shared runtime clients expose ``model``.  The evidence protocol uses
    # a stable ``model_name`` field so records remain self-describing.
    client.model_name = str(getattr(client, "model", provider))
    return client


def candidate_passages(
    mentions: list[dict[str, Any]],
    passages_by_article: dict[str, list[dict[str, Any]]],
    *,
    maximum_per_article: int,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Pair each normalized fusion mention with its containing passage.

    This is source-location resolution rather than biological interpretation.
    Repeated mention/passage pairs are collapsed deterministically before a
    costly model call is made.
    """
    selected: list[tuple[dict[str, Any], dict[str, Any]]] = []
    seen: set[tuple[str, str, str]] = set()
    per_article: dict[str, int] = defaultdict(int)
    for mention in mentions:
        article_id = str(mention.get("article_id") or "")
        entity_id = str(mention.get("entity_id") or "")
        sentence = str(mention.get("sentence") or "").strip()
        if not article_id or not entity_id or not sentence:
            continue
        for passage in passages_by_article.get(article_id, []):
            text = str(passage.get("text") or "")
            if sentence not in text:
                continue
            key = (article_id, entity_id, str(passage.get("passage_id") or ""))
            if key in seen:
                continue
            if per_article[article_id] >= maximum_per_article:
                break
            seen.add(key)
            per_article[article_id] += 1
            selected.append((mention, passage))
    return selected


def assertion_to_claim_row(
    assertion: NeuralAssertion,
    *,
    subject: dict[str, Any],
    passage: dict[str, Any],
) -> dict[str, Any]:
    """Adapt a grounded assertion to the versioned literature-claim table."""
    return {
        "claim_id": stable_id(
            "neural-claim", assertion.article_id, assertion.subject_entity_id,
            assertion.predicate, assertion.object_text, assertion.polarity,
            assertion.evidence_quote,
        ),
        "article_id": assertion.article_id,
        "subject_type": subject.get("entity_type") or "fusion",
        "subject_id": subject.get("normalized_id") or subject.get("label") or assertion.subject_entity_id,
        "predicate": assertion.predicate,
        "object_type": "entity" if assertion.object_entity_id else "text",
        "object_id": assertion.object_entity_id,
        "object_text": assertion.object_text,
        "polarity": assertion.polarity,
        "certainty": assertion.certainty,
        "discourse_role": assertion.discourse_role,
        "evidence_type": assertion.evidence_type,
        "cancer_type": None,
        "cell_line": None,
        "sample_context": None,
        "assay_method": None,
        "validation_method": None,
        "section_name": passage.get("section_name"),
        "passage_id": assertion.passage_id,
        "evidence_sentence": assertion.evidence_quote,
        "evidence_paragraph": passage.get("text"),
        "study_design": None,
        "model_system": None,
        "comparator": None,
        "outcome": None,
        "evidence_strength": assertion.evidence_strength,
        "assertion_status": assertion.assertion_status,
        "source_scope": passage.get("source_scope") or "SENTENCE_ONLY",
        "context_quality": "PARAGRAPH_LINKED" if passage.get("text") else "SENTENCE_ONLY",
        "extractor_name": "neural-symbolic-literature",
        "extractor_version": "1.0.0",
        "extractor_confidence": assertion.neural_confidence,
        # Kept solely for backwards-compatible storage; this mode does not
        # require or imply a human-review workflow.
        "review_status": "AUTO_NEURAL",
        "reviewer_comment": None,
        "neural_confidence": assertion.neural_confidence,
        "evidence_state": "AUTO_GROUNDED",
        "model_name": assertion.model_name,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--mentions", type=Path, required=True)
    parser.add_argument("--passages", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aggregate-output", type=Path, required=True)
    parser.add_argument("--provider", choices=("deepseek", "ollama"),
                        default=os.getenv("NEUROSYMBOLIC_PROVIDER", "deepseek"))
    parser.add_argument("--max-passages-per-article", type=int,
                        default=int(os.getenv("NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE", "3")))
    args = parser.parse_args()
    if args.max_passages_per_article < 1:
        raise SystemExit("--max-passages-per-article must be at least 1")

    all_entities = read_jsonl(args.entities)
    entity_by_id = {str(row.get("entity_id")): row for row in all_entities}
    fusion_mentions = [
        mention for mention in read_jsonl(args.mentions)
        if (entity_by_id.get(str(mention.get("entity_id"))) or {}).get("entity_type") in {"fusion", "fusion_rna"}
    ]
    passages_by_article: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for passage in read_jsonl(args.passages):
        passages_by_article[str(passage.get("article_id") or "")].append(passage)

    extractor = NeuralSymbolicExtractor(configured_client(args.provider))
    assertions: list[NeuralAssertion] = []
    claims: list[dict[str, Any]] = []
    for mention, passage in candidate_passages(
        fusion_mentions, passages_by_article,
        maximum_per_article=args.max_passages_per_article,
    ):
        subject = entity_by_id[str(mention["entity_id"])]
        # A provider error is intentionally propagated: silently swapping in
        # rule-based output would make the extractor provenance untruthful.
        extracted = extractor.extract(
            article_id=str(mention["article_id"]),
            subject_entity_id=str(mention["entity_id"]),
            subject_label=str(subject.get("label") or subject["entity_id"]),
            passage=str(passage.get("text") or ""),
            passage_id=passage.get("passage_id"),
            entities=all_entities,
        )
        assertions.extend(extracted)
        claims.extend(assertion_to_claim_row(item, subject=subject, passage=passage) for item in extracted)

    # A neural model can see the same source sentence through multiple
    # normalized mentions.  Deduplicate semantic claims before validation,
    # rather than treating distinct extraction event IDs as distinct evidence.
    unique_claims = deduplicate_claims(claims)
    write_jsonl(args.output, unique_claims)
    write_jsonl(args.aggregate_output, aggregate_assertions(assertions))
    print(
        f"neural_claims={len(unique_claims)} assertions={len(assertions)} "
        f"aggregates={len(aggregate_assertions(assertions))} provider={args.provider}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
