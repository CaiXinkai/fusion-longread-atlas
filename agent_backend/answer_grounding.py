"""Deterministic, output-side grounding controls for scientific answers.

The model must render literature conclusions with ``[Claim ID: <id>]``.  This
module verifies those references against the current turn's reviewed outputs.
It also blocks sequence-functional conclusions until an upstream sequence
validation contract explicitly reports VERIFIED.
"""
from __future__ import annotations

import re
from typing import Any

from neurosymbolic_runtime import collect_claims


CLAIM_REF = re.compile(r"\[\s*Claim\s*ID\s*[:：]\s*([^\]]+)\]", re.IGNORECASE)
SEQUENCE_ASSERTION = re.compile(
    r"(?:完整(?:的)?(?:激酶区|激酶结构域)|(?:ORF|开放阅读框).{0,12}(?:保留|完整)|"
    r"无移码|未发生移码|in[- ]?frame|intact (?:kinase )?domain|complete ORF|no frameshift)",
    re.IGNORECASE,
)
LITERATURE_ASSERTION = re.compile(
    r"(?:(?:研究|文献|实验|患者|队列|细胞系).{0,40}(?:显示|表明|发现|支持|证实|响应|耐药|相关|抑制|促进)|"
    r"(?:study|trial|patient|cohort|cell line).{0,60}(?:show|find|support|confirm|respond|resistan|associat|inhibit|promot))",
    re.IGNORECASE,
)


def _sequence_status(outputs: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Read, but never infer, the upstream sequence-validation state."""
    statuses: list[str] = []
    artifacts: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            contract = value.get("sequence_validation")
            if isinstance(contract, dict):
                statuses.append(str(contract.get("status") or "UNAVAILABLE").upper())
                for key in ("fasta_artifact", "orf_artifact", "domain_artifact", "annotation_artifact"):
                    if contract.get(key):
                        artifacts.add(str(contract[key]))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for output in outputs:
        visit(output.get("data") if isinstance(output, dict) else output)
    status = "VERIFIED" if "VERIFIED" in statuses else (statuses[0] if statuses else "UNAVAILABLE")
    return status, sorted(artifacts)


def verify_answer_grounding(
    answer: str, outputs: list[dict[str, Any]], language: str = "zh",
) -> tuple[str, dict[str, Any]]:
    """Validate explicit Claim references and gate sequence assertions.

    Invalid Claim references are removed and their containing line is labelled
    as unverified.  This is intentionally deterministic: semantic similarity
    from a second model may be added later, but cannot override this check.
    """
    claims = collect_claims(outputs)
    by_id = {str(item.get("claim_id")): item for item in claims if item.get("claim_id")}
    mapped: list[dict[str, Any]] = []
    invalid_ids: set[str] = set()
    unsupported_lines = 0
    sequence_status, sequence_artifacts = _sequence_status(outputs)
    sequence_blocked = 0
    rendered: list[str] = []

    for line_number, line in enumerate(answer.splitlines(), 1):
        refs: list[str] = []
        for match in CLAIM_REF.finditer(line):
            refs.extend(part.strip() for part in re.split(r"[,，;；]", match.group(1)) if part.strip())
        valid = [claim_id for claim_id in refs if claim_id in by_id]
        invalid = [claim_id for claim_id in refs if claim_id not in by_id]
        if invalid:
            invalid_ids.update(invalid)
            line = CLAIM_REF.sub("", line).rstrip()
            prefix = "待核验（不作为结论）：" if language == "zh" else "Unverified (not a conclusion): "
            line = prefix + line.lstrip("- ")
            unsupported_lines += 1
        elif by_id and not refs and LITERATURE_ASSERTION.search(line):
            prefix = "待核验（不作为结论）：" if language == "zh" else "Unverified (not a conclusion): "
            line = prefix + line.lstrip("- ")
            unsupported_lines += 1
        for claim_id in valid:
            claim = by_id[claim_id]
            mapped.append({
                "line": line_number,
                "claim_id": claim_id,
                "article_id": claim.get("article_id"),
                "passage_id": claim.get("passage_id"),
                "graph_layer": claim.get("graph_layer"),
            })
        if SEQUENCE_ASSERTION.search(line) and sequence_status != "VERIFIED":
            sequence_blocked += 1
            line = (
                "序列功能结论暂不可用：全长 FASTA、注释及 ORF/结构域联合校验尚未达到 VERIFIED 状态。"
                if language == "zh" else
                "Sequence-functional conclusion unavailable: full-length FASTA, annotation, and ORF/domain validation are not VERIFIED."
            )
        rendered.append(line)

    return "\n".join(rendered), {
        "contract_version": "1.0",
        "available_claim_count": len(by_id),
        "mapped_statement_count": len({item["line"] for item in mapped}),
        "statement_claim_map": mapped,
        "invalid_claim_reference_count": len(invalid_ids),
        "unsupported_statement_count": unsupported_lines,
        "sequence_validation_status": sequence_status,
        "sequence_validation_artifacts": sequence_artifacts,
        "sequence_assertion_blocked_count": sequence_blocked,
        "degraded": bool(invalid_ids or unsupported_lines or sequence_blocked),
    }
