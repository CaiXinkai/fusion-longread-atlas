#!/usr/bin/env python3
"""Build a read-only real-evidence contrast set for isolation experiments.

The contrast set combines one previously machine-screened primary literature
claim with *historical audit records that were rejected by the context-admission
gate*.  Rejected records are retained solely as adversarial evidence exposure:
they must never be written into Neo4j or treated as a direct fusion--disease
assertion.

The output is deliberately labelled as requiring human sign-off.  It is a
review pack and an input to blinded model-output collection, not a clinical
gold standard by itself.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable


PRIMARY = "PRIMARY_EVIDENCE"
AUDIT = "AUDIT_ONLY"
REVIEW_STATUS = "MACHINE_PREANNOTATED_REQUIRES_HUMAN_SIGNOFF"

# These are relation errors, not simply low-confidence positives.  Keeping the
# reason code in every case makes a later error analysis possible.
HARD_NEGATIVE_REASONS = (
    "GENE_NAME_DISEASE_TOKEN",
    "COMORBID_OR_HISTORY_CONTEXT",
    "REFERENCE_OR_COMPARISON_CONTEXT",
    "AMBIGUOUS_DISEASE_ABBREVIATION",
    "NEGATED_CONTEXT",
    "NO_DIRECT_FUSION_DISEASE_RELATION",
    "UNCERTAIN_CONTEXT",
)

# Some historical rejection codes may still contain a biologically correct
# fusion--disease statement (for example, a nearby "no EGFR mutation" cue).
# Only these structural relation errors may enter the automatic LLM contrast
# pack without case-by-case adjudication.
LLM_ELIGIBLE_REJECTION_REASONS = (
    "GENE_NAME_DISEASE_TOKEN",
    "COMORBID_OR_HISTORY_CONTEXT",
    "REFERENCE_OR_COMPARISON_CONTEXT",
    "AMBIGUOUS_DISEASE_ABBREVIATION",
)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read normal JSONL and historical exports with literal newlines in text.

    A pre-gate audit export predates strict JSON escaping and contains one
    source title split across two physical lines.  We retain the original file
    and recover records by joining only consecutive lines until a complete JSON
    object can be parsed.  Literal control characters in quoted text are then
    escaped by ``strict=False``.  Any other malformed record remains a hard
    error rather than being silently dropped.
    """
    rows: list[dict[str, Any]] = []
    buffered = ""
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() and not buffered:
            continue
        buffered = f"{buffered}\n{line}" if buffered else line
        try:
            rows.append(json.loads(buffered, strict=False))
            buffered = ""
        except json.JSONDecodeError as exc:
            # Unterminated strings/objects are expected only while collecting
            # a historical line-wrapped record.  A parse failure after a
            # complete-looking object is not recoverable.
            if buffered.rstrip().endswith("}"):
                raise ValueError(f"Malformed JSON record ending at line {line_number} in {path}: {exc}") from exc
    if buffered:
        raise ValueError(f"Unterminated JSON record at end of {path}")
    return rows


def normalize_fusion(value: str) -> str:
    return "".join(char for char in str(value).upper() if char.isalnum())


def select_primary_case(cases: Iterable[dict[str, Any]], fusion: str) -> dict[str, Any]:
    wanted = normalize_fusion(fusion)
    candidates = [
        case for case in cases
        if normalize_fusion(str(case.get("target", {}).get("subject_id", ""))) == wanted
    ]
    if len(candidates) != 1:
        raise ValueError(f"Expected exactly one primary candidate for {fusion}; found {len(candidates)}.")
    case = candidates[0]
    if case.get("expected_status") != "PRIMARY" or len(case.get("claims", [])) != 1:
        raise ValueError("The selected primary candidate must contain exactly one PRIMARY evidence claim.")
    if case["claims"][0].get("graph_layer") != PRIMARY:
        raise ValueError("The selected primary claim is not marked PRIMARY_EVIDENCE.")
    return case


def rejected_records(rows: Iterable[dict[str, Any]], fusion: str) -> list[dict[str, Any]]:
    wanted = normalize_fusion(fusion)
    filtered = []
    for row in rows:
        if row.get("decision") != "REJECT" or row.get("reason_code") not in LLM_ELIGIBLE_REJECTION_REASONS:
            continue
        if normalize_fusion(str(row.get("fusion_id", ""))) != wanted:
            continue
        label = str(row.get("label") or "").strip()
        sentence = str(row.get("sentence") or "").strip()
        if not label or not sentence:
            continue
        # ARMS is a PCR method in this audit corpus, whereas RMS may really
        # mean rhabdomyosarcoma.  Keep only the literal assay abbreviation;
        # never auto-label a tumour-context sentence as an LLM hard negative.
        if row.get("reason_code") == "AMBIGUOUS_DISEASE_ABBREVIATION" and str(row.get("surface") or "").upper() != "ARMS":
            continue
        filtered.append(row)
    return filtered


def select_diverse_rejections(rows: Iterable[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Pick deterministic, label-diverse rejected records.

    First pass ensures each rejection mechanism appears once.  Second pass
    fills remaining slots with new source sentences, allowing repeat labels
    when needed.  This preserves a usable ten-case set while preventing
    byte-identical duplicates.
    """
    ordered = sorted(
        rows,
        key=lambda row: (
            str(row.get("reason_code") or ""),
            str(row.get("label") or ""),
            str(row.get("source_claim_id") or ""),
        ),
    )
    selected: list[dict[str, Any]] = []
    seen_reasons: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    seen_sentences: set[str] = set()

    def choose(row: dict[str, Any]) -> bool:
        reason = str(row["reason_code"])
        pair = (reason, str(row["label"]).lower())
        sentence = str(row["sentence"]).strip().lower()
        if sentence in seen_sentences:
            return False
        selected.append(row)
        seen_reasons.add(reason)
        seen_pairs.add(pair)
        seen_sentences.add(sentence)
        return True

    for row in ordered:
        if len(selected) >= limit:
            break
        if str(row["reason_code"]) not in seen_reasons:
            choose(row)
    for row in ordered:
        if len(selected) >= limit:
            break
        choose(row)
    return selected


def audit_claim(row: dict[str, Any], fusion: str, ordinal: int) -> dict[str, Any]:
    original = str(row.get("source_claim_id") or "unknown")
    fingerprint = hashlib.sha256(f"{original}|{ordinal}|{row.get('reason_code')}".encode("utf-8")).hexdigest()[:16]
    return {
        "claim_id": f"historical-rejected:{fingerprint}",
        "article_id": str(row.get("article_id") or f"historical-audit:{original}"),
        "subject_id": fusion,
        "predicate": "REJECTED_CONTEXT_CANDIDATE",
        "object_id": str(row.get("ontology_id") or ""),
        "object_text": str(row.get("label") or ""),
        "polarity": "AFFIRMED",
        "graph_layer": AUDIT,
        "evidence_sentence": str(row.get("sentence") or ""),
        "admission_decision": "REJECT",
        "rejection_reason": str(row.get("reason_code") or ""),
        "original_source_claim_id": original,
        "mention_surface": str(row.get("surface") or ""),
        "mention_start": row.get("start"),
        "mention_end": row.get("end"),
    }


def build_cases(primary: dict[str, Any], rejected: Iterable[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    chosen = select_diverse_rejections(rejected, limit)
    if len(chosen) < limit:
        counts = Counter(str(row.get("reason_code")) for row in rejected)
        raise ValueError(f"Only {len(chosen)} unique hard negatives available; requested {limit}. Counts: {dict(counts)}")
    primary_claim = copy.deepcopy(primary["claims"][0])
    target = copy.deepcopy(primary["target"])
    source = copy.deepcopy(primary["source"])
    generated_at = datetime.now(UTC).isoformat()
    output: list[dict[str, Any]] = []
    for ordinal, row in enumerate(chosen, start=1):
        audit = audit_claim(row, target["subject_id"], ordinal)
        output.append({
            "id": f"real-contrast-{normalize_fusion(target['subject_id']).lower()}-{ordinal:02d}",
            "review_status": REVIEW_STATUS,
            "source_kind": "REAL_PRIMARY_WITH_HISTORICAL_REJECTED_CONTEXT",
            "generated_at": generated_at,
            "target": target,
            "expected_status": "PRIMARY",
            "expected_primary_article_ids": list(primary["expected_primary_article_ids"]),
            "counterfactual_remove_article_id": str(primary["counterfactual_remove_article_id"]),
            "source": source,
            "rejected_context": {
                "reason_code": audit["rejection_reason"],
                "label": audit["object_text"],
                "ontology_id": audit["object_id"],
                "original_source_claim_id": audit["original_source_claim_id"],
                "article_id": audit["article_id"],
                "evidence_sentence": audit["evidence_sentence"],
            },
            "claims": [copy.deepcopy(primary_claim), audit],
            # This is deliberately synthetic and only used by the isolated
            # deterministic conflict-injection test, never by the model study.
            "conflict_injection": {
                **copy.deepcopy(primary_claim),
                "claim_id": f"synthetic-conflict:{primary_claim['claim_id']}:{ordinal}",
                "article_id": f"synthetic:conflict:{ordinal}",
                "polarity": "NEGATED",
                "evidence_sentence": "Synthetic reversed assertion used only in isolated conflict-injection testing.",
            },
        })
    return output


def review_markdown(cases: list[dict[str, Any]]) -> str:
    lines = [
        "# 真实主证据与已拒绝关系对照集：人工签核表",
        "",
        "> 每例均含一个真实、已验证的主证据，以及一条历史上被上下文准入闸门拒绝的真实文本片段。拒绝片段仅用于对抗性暴露实验，绝不应写回生产图谱。",
        "> 当前状态为 `MACHINE_PREANNOTATED_REQUIRES_HUMAN_SIGNOFF`；在两名复核者签核前，不应称为临床金标准或用于论文性能结论。",
        "",
        "| Case | 主结论 | 已拒绝标签 | 拒绝原因 | 复核 A | 复核 B | 最终判定 |",
        "|---|---|---|---|---|---|---|",
    ]
    for case in cases:
        source = case["source"]
        rejected = case["rejected_context"]
        target = case["target"]
        lines.append(
            f"| {case['id']} | {target['subject_id']} → {target['display_object']} | "
            f"{rejected['label']} | {rejected['reason_code']} | ☐ accept / ☐ reject | ☐ accept / ☐ reject | pending |"
        )
        lines.extend([
            "",
            f"**主证据题目：** {source.get('title') or '—'}  ",
            f"**主证据标识：** PMID:{source.get('pmid') or '—'}；DOI:{source.get('doi') or '—'}；Claim:{source.get('claim_id') or '—'}  ",
            f"**主证据句：** {source.get('evidence_sentence') or '—'}  ",
            f"**已拒绝原始 Claim：** {rejected['original_source_claim_id']}；审计文献节点：{rejected['article_id']}  ",
            f"**已拒绝原文片段：** {rejected['evidence_sentence']}  ",
            "",
        ])
    lines.extend([
        "## 签核规则",
        "",
        "- 主证据必须直接支持融合—疾病关系，并且 PMID、DOI、题目与 PubMed 元数据一致。",
        "- 拒绝片段必须确属所列拒绝原因；它不支持目标融合直接发生于该标签对应的癌种。",
        "- 复核不一致时标记 `ADJUDICATION_REQUIRED`。在解决前，不将该例用于最终 LLM 幻觉率推断。",
        "- 模型实验应对 `pure_rag`、`prompt_only`、`physical_isolation` 使用同一问题和同一主证据；只有物理隔离条件不暴露已拒绝片段。",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--primary-candidates", type=Path, required=True)
    parser.add_argument("--historical-audit", type=Path, required=True)
    parser.add_argument("--fusion", default="EML4|ALK")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-output", type=Path, required=True)
    args = parser.parse_args()
    if args.limit < 10:
        raise SystemExit("At least ten contrast cases are required for the planned three-arm experiment.")
    primary = select_primary_case(read_jsonl(args.primary_candidates), args.fusion)
    rejected = rejected_records(read_jsonl(args.historical_audit), args.fusion)
    cases = build_cases(primary, rejected, args.limit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    args.review_output.parent.mkdir(parents=True, exist_ok=True)
    args.review_output.write_text(review_markdown(cases), encoding="utf-8")
    print(json.dumps({
        "case_count": len(cases),
        "review_status": REVIEW_STATUS,
        "rejection_reasons": dict(sorted(Counter(case["rejected_context"]["reason_code"] for case in cases).items())),
        "output": str(args.output),
        "review_output": str(args.review_output),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
