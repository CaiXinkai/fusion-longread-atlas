#!/usr/bin/env python3
"""Discover explicit fusion mentions with a neural model, then normalize symbols.

There is deliberately no gene-pair regex or biological keyword classifier in
this path.  The model proposes only source-quoted fusion partners; the
symbolic portion resolves those strings through the run's versioned HGNC
dictionary and records unresolved candidates separately for audit.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "agent_backend"))

from skill_llm import DeepSeekClient, OllamaClient  # noqa: E402

from common import read_jsonl, stable_id, write_jsonl  # noqa: E402
from neurosymbolic_evidence import NeuralFusionMention, NeuralSymbolicExtractor  # noqa: E402


def configured_client(provider: str):
    client = DeepSeekClient() if provider == "deepseek" else OllamaClient()
    client.model_name = str(getattr(client, "model", provider))
    return client


def load_symbol_index(path: Path) -> dict[str, str | None]:
    """Return exact, unambiguous HGNC symbol/alias resolutions.

    Ambiguous aliases deliberately resolve to ``None`` rather than choosing a
    biologically arbitrary partner.
    """
    candidates: dict[str, set[str]] = defaultdict(set)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            symbol = str(row.get("symbol") or "").strip().upper()
            if not symbol:
                continue
            candidates[symbol].add(symbol)
            for alias in str(row.get("aliases") or "").split("|"):
                alias = alias.strip().upper()
                if alias:
                    candidates[alias].add(symbol)
    return {token: next(iter(symbols)) if len(symbols) == 1 else None for token, symbols in candidates.items()}


def normalized_partner(value: str, index: dict[str, str | None]) -> str | None:
    return index.get(value.strip().upper())


def selected_passages(passages: list[dict[str, Any]], maximum_per_article: int) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for passage in passages:
        if str(passage.get("text") or "").strip():
            grouped[str(passage.get("article_id") or "")].append(passage)
    selected: list[dict[str, Any]] = []
    for article_id in sorted(grouped):
        values = sorted(grouped[article_id], key=lambda row: (int(row.get("ordinal") or 0), str(row.get("passage_id") or "")))
        selected.extend(values[:maximum_per_article])
    return selected


def entity_and_mention(candidate: NeuralFusionMention, passage: dict[str, Any], symbol_index: dict[str, str | None]):
    left = normalized_partner(candidate.left_gene_text, symbol_index)
    right = normalized_partner(candidate.right_gene_text, symbol_index)
    if not left or not right:
        return None, None, {
            "article_id": candidate.article_id,
            "passage_id": candidate.passage_id,
            "left_gene_text": candidate.left_gene_text,
            "right_gene_text": candidate.right_gene_text,
            "evidence_quote": candidate.evidence_quote,
            "neural_confidence": candidate.neural_confidence,
            "model_name": candidate.model_name,
            "state": "AUTO_UNRESOLVED_SYMBOL",
        }
    label = f"{left}--{right}"
    entity_id = stable_id("fusion", left, right)
    text = str(passage.get("text") or "")
    start = text.find(candidate.evidence_quote)
    entity = {
        "entity_id": entity_id,
        "entity_type": "fusion",
        "label": label,
        "normalized_id": label,
        "attributes": {
            "left_gene": left,
            "right_gene": right,
            "normalization": "hgnc_symbol_or_unambiguous_alias",
            "source": "neural_symbolic_discovery",
        },
    }
    mention = {
        "mention_id": stable_id("neural-fusion-mention", candidate.article_id, entity_id, candidate.passage_id, candidate.evidence_quote),
        "article_id": candidate.article_id,
        "entity_id": entity_id,
        "surface_text": candidate.evidence_quote,
        "start": start if start >= 0 else None,
        "end": start + len(candidate.evidence_quote) if start >= 0 else None,
        "sentence": candidate.evidence_quote,
        "extractor": "neural-symbolic-fusion-discovery/1.0.0",
        "confidence": candidate.neural_confidence,
    }
    audit = {
        "article_id": candidate.article_id,
        "passage_id": candidate.passage_id,
        "left_gene_text": candidate.left_gene_text,
        "right_gene_text": candidate.right_gene_text,
        "normalized_left_gene": left,
        "normalized_right_gene": right,
        "fusion_entity_id": entity_id,
        "evidence_quote": candidate.evidence_quote,
        "neural_confidence": candidate.neural_confidence,
        "model_name": candidate.model_name,
        "state": "AUTO_GROUNDED_NORMALIZED",
    }
    return entity, mention, audit


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--passages", type=Path, required=True)
    parser.add_argument("--gene-dictionary", type=Path, required=True)
    parser.add_argument("--entities-output", type=Path, required=True)
    parser.add_argument("--mentions-output", type=Path, required=True)
    parser.add_argument("--audit-output", type=Path, required=True)
    parser.add_argument("--provider", choices=("deepseek", "ollama"),
                        default=os.getenv("NEUROSYMBOLIC_PROVIDER", "deepseek"))
    parser.add_argument("--max-passages-per-article", type=int,
                        default=int(os.getenv("NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE", "3")))
    args = parser.parse_args()
    if args.max_passages_per_article < 1:
        raise SystemExit("--max-passages-per-article must be at least 1")

    symbol_index = load_symbol_index(args.gene_dictionary)
    extractor = NeuralSymbolicExtractor(configured_client(args.provider))
    entities: dict[str, dict[str, Any]] = {}
    mentions: dict[str, dict[str, Any]] = {}
    audit: list[dict[str, Any]] = []
    passage_count = 0
    for passage in selected_passages(read_jsonl(args.passages), args.max_passages_per_article):
        passage_count += 1
        article_id = str(passage.get("article_id") or "")
        passage_id = passage.get("passage_id")
        candidates = extractor.discover_fusions(
            article_id=article_id,
            passage=str(passage.get("text") or ""),
            passage_id=passage_id,
        )
        if not candidates:
            audit.append({
                "article_id": article_id, "passage_id": passage_id,
                "model_name": str(getattr(extractor.client, "model_name", args.provider)),
                "state": "AUTO_NO_GROUNDED_FUSION",
            })
        for candidate in candidates:
            entity, mention, record = entity_and_mention(candidate, passage, symbol_index)
            audit.append(record)
            if entity is not None and mention is not None:
                entities[entity["entity_id"]] = entity
                mentions[mention["mention_id"]] = mention
    write_jsonl(args.entities_output, entities.values())
    write_jsonl(args.mentions_output, mentions.values())
    write_jsonl(args.audit_output, audit)
    print(
        f"discovery_passages={passage_count} normalized_fusions={len(entities)} "
        f"fusion_mentions={len(mentions)} audit_records={len(audit)} provider={args.provider}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
