"""Neural extraction with symbolic grounding, identity, and evidence aggregation.

This module intentionally contains no keyword classifier for biological meaning.
The neural provider classifies a supplied passage into a closed relation ontology;
the symbolic layer only verifies source anchoring, normalizes known entities, keeps
contradictions, and aggregates independently identified articles.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any, Protocol


PREDICATES = (
    "ASSOCIATED_WITH_CLINICAL_CONTEXT",
    "ASSOCIATED_WITH_DRUG_RESPONSE",
    "ASSOCIATED_WITH_RESISTANCE",
    "ASSOCIATED_WITH_FUNCTION",
    "ASSOCIATED_WITH_PATHWAY",
    "THERAPEUTIC_RELEVANCE_CANDIDATE",
    "DETECTED_IN",
    "MENTIONED_IN",
)
POLARITIES = ("AFFIRMED", "NEGATED", "UNCERTAIN")
CERTAINTIES = ("HIGH", "MODERATE", "LOW")
EVIDENCE_TYPES = (
    "LITERATURE_MENTION",
    "SAMPLE_DETECTION",
    "COHORT_ASSOCIATION",
    "FUNCTIONAL_ASSAY",
    "MECHANISTIC_EVIDENCE",
    "COMPUTATIONAL_PREDICTION",
    "CLINICAL_ASSOCIATION",
    "THERAPEUTIC_RESPONSE",
)
DISCOURSE_ROLES = (
    "AUTHOR_RESULT",
    "AUTHOR_CONCLUSION",
    "BACKGROUND",
    "CITED_RESULT",
    "METHOD",
    "HYPOTHESIS",
)
EVIDENCE_STRENGTHS = (
    "MENTION_ONLY",
    "DIRECT_DETECTION_CANDIDATE",
    "ASSOCIATION_CANDIDATE",
    "DIRECT_EXPERIMENT_CANDIDATE",
)
ASSERTION_STATUSES = ("OBSERVED", "INTERPRETIVE", "HYPOTHESIS", "BACKGROUND")


class StructuredChatClient(Protocol):
    """Minimal adapter implemented by DeepSeek or Ollama clients."""

    model_name: str

    def chat(self, messages: list[dict[str, str]], response_schema: dict[str, Any]) -> str:
        ...


@dataclass(frozen=True)
class NeuralAssertion:
    article_id: str
    subject_entity_id: str
    predicate: str
    object_text: str
    object_entity_id: str | None
    polarity: str
    certainty: str
    discourse_role: str
    evidence_type: str
    evidence_strength: str
    assertion_status: str
    evidence_quote: str
    passage_id: str | None
    neural_confidence: float
    model_name: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NeuralFusionMention:
    """A model-proposed fusion spelling anchored to one supplied passage."""

    article_id: str
    left_gene_text: str
    right_gene_text: str
    evidence_quote: str
    passage_id: str | None
    neural_confidence: float
    model_name: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalized(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def response_schema() -> dict[str, Any]:
    """Schema supplied to a neural provider; it is an ontology, not a classifier."""
    return {
        "type": "object",
        "properties": {
            "assertions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "predicate": {"type": "string", "enum": list(PREDICATES)},
                        "object_text": {"type": "string"},
                        "polarity": {"type": "string", "enum": list(POLARITIES)},
                        "certainty": {"type": "string", "enum": list(CERTAINTIES)},
                        "discourse_role": {"type": "string", "enum": list(DISCOURSE_ROLES)},
                        "evidence_type": {"type": "string", "enum": list(EVIDENCE_TYPES)},
                        "evidence_strength": {"type": "string", "enum": list(EVIDENCE_STRENGTHS)},
                        "assertion_status": {"type": "string", "enum": list(ASSERTION_STATUSES)},
                        "evidence_quote": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": [
                        "predicate", "object_text", "polarity", "certainty",
                        "discourse_role", "evidence_type", "evidence_strength", "assertion_status",
                        "evidence_quote", "confidence",
                    ],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["assertions"],
        "additionalProperties": False,
    }


def fusion_discovery_schema() -> dict[str, Any]:
    """Schema for model discovery; normalization happens outside the model."""
    return {
        "type": "object",
        "properties": {
            "fusions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "left_gene": {"type": "string"},
                        "right_gene": {"type": "string"},
                        "evidence_quote": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["left_gene", "right_gene", "evidence_quote", "confidence"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["fusions"],
        "additionalProperties": False,
    }


def fusion_discovery_messages(passage: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Identify only explicitly stated gene fusions in the supplied passage. "
                "For each, return its 5-prime/left and 3-prime/right partner as written. "
                "Do not infer a fusion from co-mentioned genes. evidence_quote must be an "
                "exact contiguous quotation from the passage. Return no fusions if none are stated. "
                "Use only the supplied JSON schema."
            ),
        },
        {"role": "user", "content": json.dumps({"passage": passage}, ensure_ascii=False)},
    ]


def extraction_messages(subject_label: str, passage: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Extract only assertions explicitly supported by the supplied passage. "
                "The subject is the supplied fusion. Do not infer a mechanism, clinical "
                "effect, or relation that is absent from the passage. For every assertion, "
                "evidence_quote must be an exact contiguous quotation from the passage. "
                "Return no assertions if the passage merely mentions the fusion without a "
                "supported relation. Use only the supplied JSON schema."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {"subject_fusion": subject_label, "passage": passage},
                ensure_ascii=False,
            ),
        },
    ]


def _known_entity_index(entities: list[dict[str, Any]]) -> dict[str, str]:
    index: dict[str, str] = {}
    for entity in entities:
        entity_id = str(entity.get("entity_id") or "")
        if not entity_id:
            continue
        for value in (entity.get("label"), entity.get("normalized_id")):
            key = _normalized(value)
            if key:
                index.setdefault(key, entity_id)
    return index


def parse_neural_assertions(
    raw: str,
    *,
    article_id: str,
    subject_entity_id: str,
    passage: str,
    passage_id: str | None,
    entities: list[dict[str, Any]],
    model_name: str,
) -> list[NeuralAssertion]:
    """Validate model output and retain only source-grounded statements.

    Quote containment is a provenance check, not a hand-authored biological rule.
    """
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Neural extractor returned invalid JSON") from exc
    assertions = payload.get("assertions")
    if not isinstance(assertions, list):
        raise ValueError("Neural extractor response must contain an assertions list")

    known_entities = _known_entity_index(entities)
    normalized_passage = _normalized(passage)
    results: list[NeuralAssertion] = []
    seen: set[tuple[str, str, str, str]] = set()
    for item in assertions:
        if not isinstance(item, dict):
            continue
        predicate = str(item.get("predicate") or "")
        polarity = str(item.get("polarity") or "")
        certainty = str(item.get("certainty") or "")
        discourse_role = str(item.get("discourse_role") or "")
        evidence_type = str(item.get("evidence_type") or "")
        evidence_strength = str(item.get("evidence_strength") or "")
        assertion_status = str(item.get("assertion_status") or "")
        object_text = str(item.get("object_text") or "").strip()
        quote = str(item.get("evidence_quote") or "").strip()
        if (
            predicate not in PREDICATES
            or polarity not in POLARITIES
            or certainty not in CERTAINTIES
            or discourse_role not in DISCOURSE_ROLES
            or evidence_type not in EVIDENCE_TYPES
            or evidence_strength not in EVIDENCE_STRENGTHS
            or assertion_status not in ASSERTION_STATUSES
        ):
            continue
        if not object_text or not quote or _normalized(quote) not in normalized_passage:
            continue
        try:
            confidence = float(item.get("confidence"))
        except (TypeError, ValueError):
            continue
        if not 0 <= confidence <= 1:
            continue
        key = (predicate, _normalized(object_text), polarity, _normalized(quote))
        if key in seen:
            continue
        seen.add(key)
        results.append(NeuralAssertion(
            article_id=article_id,
            subject_entity_id=subject_entity_id,
            predicate=predicate,
            object_text=object_text,
            object_entity_id=known_entities.get(_normalized(object_text)),
            polarity=polarity,
            certainty=certainty,
            discourse_role=discourse_role,
            evidence_type=evidence_type,
            evidence_strength=evidence_strength,
            assertion_status=assertion_status,
            evidence_quote=quote,
            passage_id=passage_id,
            neural_confidence=confidence,
            model_name=model_name,
        ))
    return results


def parse_neural_fusion_mentions(
    raw: str,
    *,
    article_id: str,
    passage: str,
    passage_id: str | None,
    model_name: str,
) -> list[NeuralFusionMention]:
    """Validate neural discovery output without any gene/fusion content rule."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Neural fusion discovery returned invalid JSON") from exc
    candidates = payload.get("fusions")
    if not isinstance(candidates, list):
        raise ValueError("Neural fusion discovery response must contain a fusions list")
    normalized_passage = _normalized(passage)
    results: list[NeuralFusionMention] = []
    seen: set[tuple[str, str, str]] = set()
    for item in candidates:
        if not isinstance(item, dict):
            continue
        left = str(item.get("left_gene") or "").strip()
        right = str(item.get("right_gene") or "").strip()
        quote = str(item.get("evidence_quote") or "").strip()
        if not left or not right or not quote or _normalized(quote) not in normalized_passage:
            continue
        try:
            confidence = float(item.get("confidence"))
        except (TypeError, ValueError):
            continue
        if not 0 <= confidence <= 1:
            continue
        key = (_normalized(left), _normalized(right), _normalized(quote))
        if key in seen:
            continue
        seen.add(key)
        results.append(NeuralFusionMention(
            article_id=article_id, left_gene_text=left, right_gene_text=right,
            evidence_quote=quote, passage_id=passage_id,
            neural_confidence=confidence, model_name=model_name,
        ))
    return results


class NeuralSymbolicExtractor:
    """Calls a neural model while keeping symbolic input and output boundaries."""

    def __init__(self, client: StructuredChatClient):
        self.client = client

    def extract(
        self,
        *,
        article_id: str,
        subject_entity_id: str,
        subject_label: str,
        passage: str,
        passage_id: str | None,
        entities: list[dict[str, Any]],
    ) -> list[NeuralAssertion]:
        raw = self.client.chat(extraction_messages(subject_label, passage), response_schema())
        return parse_neural_assertions(
            raw,
            article_id=article_id,
            subject_entity_id=subject_entity_id,
            passage=passage,
            passage_id=passage_id,
            entities=entities,
            model_name=str(getattr(self.client, "model_name", "configured-neural-model")),
        )

    def discover_fusions(
        self, *, article_id: str, passage: str, passage_id: str | None,
    ) -> list[NeuralFusionMention]:
        raw = self.client.chat(fusion_discovery_messages(passage), fusion_discovery_schema())
        return parse_neural_fusion_mentions(
            raw, article_id=article_id, passage=passage, passage_id=passage_id,
            model_name=str(getattr(self.client, "model_name", "configured-neural-model")),
        )


def aggregate_assertions(assertions: list[NeuralAssertion]) -> list[dict[str, Any]]:
    """Aggregate independent sources without suppressing contradictory assertions."""
    by_relation: dict[tuple[str, str, str], list[NeuralAssertion]] = defaultdict(list)
    for item in assertions:
        by_relation[(item.subject_entity_id, item.predicate, _normalized(item.object_text))].append(item)

    summaries: list[dict[str, Any]] = []
    for (subject_id, predicate, object_key), rows in sorted(by_relation.items()):
        polarity_counts: dict[str, int] = defaultdict(int)
        article_ids = set()
        passage_ids = set()
        weighted_confidence = 0.0
        for row in rows:
            polarity_counts[row.polarity] += 1
            article_ids.add(row.article_id)
            if row.passage_id:
                passage_ids.add(row.passage_id)
            weighted_confidence += row.neural_confidence
        # This is a descriptive state, not a biological acceptance rule.
        state = "AUTO_CONFLICTING" if len([count for count in polarity_counts.values() if count]) > 1 else "AUTO_GROUNDED"
        representative = max(rows, key=lambda row: (row.neural_confidence, row.article_id))
        summaries.append({
            "subject_entity_id": subject_id,
            "predicate": predicate,
            "object_text": representative.object_text,
            "object_entity_id": representative.object_entity_id,
            "assertion_count": len(rows),
            "independent_article_count": len(article_ids),
            "grounded_passage_count": len(passage_ids),
            "polarity_counts": dict(sorted(polarity_counts.items())),
            "mean_neural_confidence": round(weighted_confidence / len(rows), 6),
            "evidence_state": state,
        })
    return summaries
