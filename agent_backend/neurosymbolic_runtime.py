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
CONCLUSION_PRIMARY = "PRIMARY"
CONCLUSION_INSUFFICIENT = "INSUFFICIENT"
CONCLUSION_CONFLICTING = "CONFLICTING"


def _effective_graph_layer(claim: dict[str, Any]) -> str:
    """Return the runtime eligibility layer for a retrieved claim.

    A missing graph layer is never interpreted as evidence eligibility.  This
    matters for legacy graph rows and partial exports: otherwise a newly
    introduced claim type could silently bypass the ontology gate merely
    because it lacks a field.
    """
    layer = claim.get("graph_layer")
    if layer in {PRIMARY, CONTEXT, AUDIT}:
        return str(layer)
    return AUDIT


def _claim_payload(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    payload = value.get("claim")
    payload = payload if isinstance(payload, dict) else value
    if not isinstance(payload.get("predicate"), str):
        return None
    claim = {**value, **payload}
    original_layer = claim.get("graph_layer")
    claim["graph_layer"] = _effective_graph_layer(claim)
    if original_layer not in {PRIMARY, CONTEXT, AUDIT}:
        # This is provenance for the runtime audit, not an LLM judgement.
        claim["symbolic_auto_downgraded"] = True
    return claim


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


def conclusion_key(claim: dict[str, Any]) -> tuple[str, str, str]:
    """Return the canonical subject--predicate--object key for a conclusion."""
    return (
        str(claim.get("subject_id") or claim.get("gene_pair_id") or ""),
        str(claim.get("predicate") or ""),
        str(claim.get("object_id") or claim.get("object_text") or ""),
    )


def aggregate_conclusion_states(claims: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Aggregate typed claims into auditable conclusion states.

    Only independently article-anchored PRIMARY claims participate.  Missing
    polarity is conservatively interpreted as AFFIRMED for backward-compatible
    historical claims; all other layers remain incapable of promoting a direct
    conclusion.  A key with both affirmed and negated primary evidence is
    explicitly CONFLICTING, never resolved by vote.
    """
    grouped: dict[tuple[str, str, str], dict[str, set[str]]] = defaultdict(
        lambda: {"AFFIRMED": set(), "NEGATED": set()}
    )
    for raw in claims:
        claim = _claim_payload(raw)
        if claim is None or claim.get("graph_layer") != PRIMARY:
            continue
        key = conclusion_key(claim)
        # A legacy retrieved claim can lack a normalized subject identifier.
        # It cannot satisfy a targeted conclusion lookup, but it can still
        # expose a polarity conflict that must block unconstrained synthesis.
        if not key[1] or not key[2]:
            continue
        polarity = str(claim.get("polarity") or "AFFIRMED").upper()
        if polarity not in {"AFFIRMED", "NEGATED"}:
            continue
        article_id = str(claim.get("article_id") or claim.get("article_canonical_id") or claim.get("claim_id") or "")
        if article_id:
            grouped[key][polarity].add(article_id)

    states: dict[tuple[str, str, str], dict[str, Any]] = {}
    for key, sources in grouped.items():
        affirmed = sorted(sources["AFFIRMED"])
        negated = sorted(sources["NEGATED"])
        state = CONCLUSION_CONFLICTING if affirmed and negated else CONCLUSION_PRIMARY if affirmed else CONCLUSION_INSUFFICIENT
        states[key] = {
            "key": {"subject_id": key[0], "predicate": key[1], "object_id": key[2]},
            "status": state,
            "affirmed_article_ids": affirmed,
            "negated_article_ids": negated,
            "primary_article_count": len(set(affirmed) | set(negated)),
        }
    return states


def conclusion_state(claims: list[dict[str, Any]], target: dict[str, str]) -> dict[str, Any]:
    """Return the deterministic state for one requested normalized conclusion."""
    key = (str(target.get("subject_id") or ""), str(target.get("predicate") or ""), str(target.get("object_id") or ""))
    return aggregate_conclusion_states(claims).get(key, {
        "key": {"subject_id": key[0], "predicate": key[1], "object_id": key[2]},
        "status": CONCLUSION_INSUFFICIENT,
        "affirmed_article_ids": [], "negated_article_ids": [], "primary_article_count": 0,
    })


def evidence_contract(outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize graph-layer eligibility and explicit polarity conflicts."""
    claims = collect_claims(outputs)
    layered = [claim for claim in claims if claim.get("graph_layer")]
    counts = Counter(str(claim.get("graph_layer") or "UNLAYERED") for claim in claims)
    auto_downgraded = sum(bool(claim.get("symbolic_auto_downgraded")) for claim in claims)
    states = aggregate_conclusion_states(claims)
    conflicts = [
        {"subject": key[0], "predicate": key[1], "object": key[2]}
        for key, value in sorted(states.items())
        if value["status"] == CONCLUSION_CONFLICTING
    ]
    return {
        "contract_version": "1.0",
        "has_layered_neural_claims": bool(layered),
        "claim_counts_by_layer": dict(sorted(counts.items())),
        "primary_claim_count": counts[PRIMARY],
        "context_claim_count": counts[CONTEXT],
        "audit_claim_count": counts[AUDIT],
        # Kept for compatibility with existing audit readers.  At runtime this
        # must always be zero: unlayered claims are deterministically AUDIT_ONLY.
        "unlayered_claim_count": counts["UNLAYERED"],
        "auto_downgraded_unlayered_claim_count": auto_downgraded,
        "primary_conflicts": conflicts,
        "conclusion_states": list(states.values()),
        "direct_conclusion_permitted": bool(counts[PRIMARY]) and not conflicts,
        "rules": [
            "Only PRIMARY_EVIDENCE can support a direct biological or clinical conclusion.",
            "CONTEXT_EVIDENCE may be described only as background or a hypothesis.",
            "AUDIT_ONLY claims must not be used as evidence in the answer.",
            "Claims without a valid graph layer are automatically downgraded to AUDIT_ONLY.",
            "Conflicting PRIMARY_EVIDENCE claims must be shown as unresolved, not reconciled by the model.",
        ],
    }


def _grounded_text(claims: list[Any]) -> str:
    """Return only source-anchored text for eligible claims, never raw passage text."""
    snippets: list[str] = []
    seen: set[str] = set()
    for value in claims:
        claim = _claim_payload(value)
        if claim is None or claim.get("graph_layer") not in {PRIMARY, CONTEXT}:
            continue
        sentence = claim.get("evidence_sentence")
        if isinstance(sentence, str):
            sentence = sentence.strip()
            if sentence and sentence not in seen:
                seen.add(sentence)
                snippets.append(sentence)
    return "\n\n".join(snippets)


def filter_observations_for_synthesis(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project retrieved evidence into a safe, source-grounded model context.

    Any explicitly audit-only or unlayered Claim is removed.  If a passage
    contained one of those Claims, its unrestricted text is also removed and
    replaced only by evidence sentences attached to retained primary/context
    Claims.  Thus a rejected relation cannot re-enter synthesis by being
    rediscovered by the language model from the original paragraph.
    """
    copied = copy.deepcopy(observations)

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            claims = value.get("claims")
            if isinstance(claims, list):
                excluded = auto_downgraded = 0
                retained = []
                for claim in claims:
                    payload = _claim_payload(claim)
                    if payload and payload.get("graph_layer") == AUDIT:
                        excluded += 1
                        auto_downgraded += bool(payload.get("symbolic_auto_downgraded"))
                    else:
                        retained.append(claim)
                value["claims"] = retained
                if excluded:
                    value["symbolic_audit_claims_excluded"] = excluded
                    if auto_downgraded:
                        value["symbolic_unlayered_claims_auto_downgraded"] = auto_downgraded
                    # Do not give the model the original paragraph after an
                    # ineligible claim was found in it.  Retained claims may
                    # supply their exact source-grounded sentence instead.
                    safe_text = _grounded_text(retained)
                    value.pop("text", None)
                    if safe_text:
                        value["source_grounded_text"] = safe_text
                    value["symbolic_raw_text_restricted"] = True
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
        lines = ["", "---", "", "## 边界与局限"]
        if not contract.get("direct_conclusion_permitted"):
            lines.append("- 当前未返回可支撑直接生物学或临床结论的主证据；以下信息只能作为背景或待核查记录。")
        if contract.get("context_claim_count"):
            lines.append(f"- {contract['context_claim_count']} 条原文锚定记录仅处于上下文层，不能表述为已证实结论。")
        if contract.get("audit_claim_count"):
            lines.append(f"- {contract['audit_claim_count']} 条本体不匹配记录已从证据综合中排除。")
        if contract.get("auto_downgraded_unlayered_claim_count"):
            lines.append(f"- {contract['auto_downgraded_unlayered_claim_count']} 条未完成证据分层的记录已自动降级至审计层，未用于回答。")
        if contract.get("primary_conflicts"):
            lines.append("- 主证据中存在肯定与否定的同一关系，系统保留冲突，不将其合并为单一结论。")
        return answer.rstrip() + "\n" + "\n".join(lines)
    lines = ["", "---", "", "## Boundaries and limitations"]
    if not contract.get("direct_conclusion_permitted"):
        lines.append("- No primary evidence was returned for a direct biological or clinical conclusion.")
    if contract.get("context_claim_count"):
        lines.append(f"- {contract['context_claim_count']} source-grounded claims are contextual only, not established conclusions.")
    if contract.get("audit_claim_count"):
        lines.append(f"- {contract['audit_claim_count']} ontology-ineligible claims were excluded from evidence synthesis.")
    if contract.get("auto_downgraded_unlayered_claim_count"):
        lines.append(f"- {contract['auto_downgraded_unlayered_claim_count']} unlayered claims were automatically downgraded to the audit layer and not used in the answer.")
    if contract.get("primary_conflicts"):
        lines.append("- Conflicting primary claims remain unresolved and are not reconciled into one conclusion.")
    return answer.rstrip() + "\n" + "\n".join(lines)
