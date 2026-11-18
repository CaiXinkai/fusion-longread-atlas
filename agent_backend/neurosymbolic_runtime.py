"""Deterministic evidence-layer controls for graph-RAG agent turns.

The language model never decides whether an automatically extracted claim is
eligible for a direct conclusion.  That decision is carried by the graph-layer
contract generated before Neo4j export and enforced again at retrieval and
rendering time.
"""
from __future__ import annotations

import copy
from collections import Counter, defaultdict
from typing import Any


PRIMARY = "PRIMARY_EVIDENCE"
CONTEXT = "CONTEXT_EVIDENCE"
AUDIT = "AUDIT_ONLY"
NEURAL_EXTRACTOR = "neural-symbolic-literature"


def _claim_payload(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    payload = value.get("claim")
    payload = payload if isinstance(payload, dict) else value
    if not isinstance(payload.get("predicate"), str):
        return None
    return {**value, **payload}


def collect_claims(outputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collect claim-shaped rows from bounded Skill results without free text parsing."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(values: Any) -> None:
        if not isinstance(values, list):
            return
        for value in values:
            claim = _claim_payload(value)
            if claim is None:
                continue
            key = str(claim.get("claim_id") or repr(sorted(claim.items())))
            if key not in seen:
                seen.add(key)
                found.append(claim)

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            add(value.get("claims"))
            for passage in value.get("passages", []) if isinstance(value.get("passages"), list) else []:
                if isinstance(passage, dict):
                    add(passage.get("claims"))
            for child in value.values():
                if isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for output in outputs:
        visit(output.get("data") if isinstance(output, dict) else output)
    return found


def evidence_contract(outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize graph-layer eligibility and explicit polarity conflicts."""
    claims = collect_claims(outputs)
    layered = [claim for claim in claims if claim.get("graph_layer")]
    counts = Counter(str(claim.get("graph_layer") or "UNLAYERED") for claim in claims)
    grouped: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for claim in claims:
        if claim.get("graph_layer") != PRIMARY:
            continue
        key = (
            str(claim.get("subject_id") or claim.get("gene_pair_id") or ""),
            str(claim.get("predicate") or ""),
            str(claim.get("object_id") or claim.get("object_text") or ""),
        )
        grouped[key].add(str(claim.get("polarity") or ""))
    conflicts = [
        {"subject": key[0], "predicate": key[1], "object": key[2]}
        for key, polarities in sorted(grouped.items())
        if {"AFFIRMED", "NEGATED"} <= polarities
    ]
    return {
        "contract_version": "1.0",
        "has_layered_neural_claims": bool(layered),
        "claim_counts_by_layer": dict(sorted(counts.items())),
        "primary_claim_count": counts[PRIMARY],
        "context_claim_count": counts[CONTEXT],
        "audit_claim_count": counts[AUDIT],
        "unlayered_claim_count": counts["UNLAYERED"],
        "primary_conflicts": conflicts,
        "direct_conclusion_permitted": bool(counts[PRIMARY]),
        "rules": [
            "Only PRIMARY_EVIDENCE can support a direct biological or clinical conclusion.",
            "CONTEXT_EVIDENCE may be described only as background or a hypothesis.",
            "AUDIT_ONLY claims must not be used as evidence in the answer.",
            "Conflicting PRIMARY_EVIDENCE claims must be shown as unresolved, not reconciled by the model.",
        ],
    }


def filter_observations_for_synthesis(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove explicitly audit-only neural claims before they reach synthesis."""
    copied = copy.deepcopy(observations)

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            claims = value.get("claims")
            if isinstance(claims, list):
                excluded = 0
                retained = []
                for claim in claims:
                    payload = _claim_payload(claim)
                    if payload and payload.get("graph_layer") == AUDIT:
                        excluded += 1
                    else:
                        retained.append(claim)
                value["claims"] = retained
                if excluded:
                    value["symbolic_audit_claims_excluded"] = excluded
            for child in value.values():
                if isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(copied)
    return copied


def constrain_answer(answer: str, contract: dict[str, Any], language: str) -> str:
    """Attach deterministic boundaries that the model cannot silently omit."""
    if not contract.get("has_layered_neural_claims"):
        return answer
    if language == "zh":
        lines = ["", "---", "", "## 神经符号证据约束"]
        if not contract.get("direct_conclusion_permitted"):
            lines.append("- 当前未返回可支撑直接生物学或临床结论的主证据；以下信息只能作为背景或待核查记录。")
        if contract.get("context_claim_count"):
            lines.append(f"- {contract['context_claim_count']} 条原文锚定记录仅处于上下文层，不能表述为已证实结论。")
        if contract.get("audit_claim_count"):
            lines.append(f"- {contract['audit_claim_count']} 条本体不匹配记录已从证据综合中排除。")
        if contract.get("primary_conflicts"):
            lines.append("- 主证据中存在肯定与否定的同一关系，系统保留冲突，不将其合并为单一结论。")
        return answer.rstrip() + "\n" + "\n".join(lines)
    lines = ["", "---", "", "## Neural-symbolic evidence constraints"]
    if not contract.get("direct_conclusion_permitted"):
        lines.append("- No primary evidence was returned for a direct biological or clinical conclusion.")
    if contract.get("context_claim_count"):
        lines.append(f"- {contract['context_claim_count']} source-grounded claims are contextual only, not established conclusions.")
    if contract.get("audit_claim_count"):
        lines.append(f"- {contract['audit_claim_count']} ontology-ineligible claims were excluded from evidence synthesis.")
    if contract.get("primary_conflicts"):
        lines.append("- Conflicting primary claims remain unresolved and are not reconciled into one conclusion.")
    return answer.rstrip() + "\n" + "\n".join(lines)
