#!/usr/bin/env python3
"""Create a read-only, reviewable real-literature candidate pack.

This tool is deliberately conservative: it reads PRIMARY_EVIDENCE from Neo4j,
requires an affirmed DETECTED_IN claim whose quoted sentence contains both a
configured fusion alias and a configured disease alias, and keeps only targets
with one independently supporting article.  Its output is *not* a gold set;
each row is marked MACHINE_PREANNOTATED_REQUIRES_HUMAN_SIGNOFF and includes
the PMID/DOI, claim ID and source sentence needed for quick human review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PRIMARY = "PRIMARY_EVIDENCE"
REVIEW_STATUS = "MACHINE_PREANNOTATED_REQUIRES_HUMAN_SIGNOFF"

# The aliases are deliberately limited to the ten planned review cases.  Adding
# a disease or fusion is a controlled configuration change, not fuzzy matching.
TARGETS: tuple[dict[str, Any], ...] = (
    {"key": "EML4ALK", "fusion": "EML4|ALK", "fusion_aliases": (r"EML4[-:|/]?ALK",), "disease": "non-small cell lung cancer", "disease_aliases": (r"non[- ]small[- ]cell lung cancer", r"\bNSCLC\b")},
    {"key": "TMPRSS2ERG", "fusion": "TMPRSS2|ERG", "fusion_aliases": (r"TMPRSS2[-:|/]?ERG",), "disease": "prostate cancer", "disease_aliases": (r"prostate cancer",)},
    {"key": "CRTC1MAML2", "fusion": "CRTC1|MAML2", "fusion_aliases": (r"CRTC1[-:|/]?MAML2",), "disease": "mucoepidermoid carcinoma", "disease_aliases": (r"mucoepidermoid carcinoma",)},
    {"key": "ETV6NTRK3", "fusion": "ETV6|NTRK3", "fusion_aliases": (r"ETV6[-:|/]?NTRK3",), "disease": "secretory carcinoma", "disease_aliases": (r"secretory carcinoma",)},
    {"key": "SS18SSX1", "fusion": "SS18|SSX1", "fusion_aliases": (r"SS18[-:|/]?SSX1",), "disease": "synovial sarcoma", "disease_aliases": (r"synovial sarcoma",)},
    {"key": "FGFR3TACC3", "fusion": "FGFR3|TACC3", "fusion_aliases": (r"FGFR3[-:|/]?TACC3",), "disease": "glioblastoma", "disease_aliases": (r"glioblastoma",)},
    {"key": "ASPSCR1TFE3", "fusion": "ASPSCR1|TFE3", "fusion_aliases": (r"ASPSCR1[-:|/]?TFE3", r"ASPL[-:|/]?TFE3"), "disease": "alveolar soft part sarcoma", "disease_aliases": (r"alveolar soft part sarcoma", r"\bASPS\b")},
    {"key": "PMLRARA", "fusion": "PML|RARA", "fusion_aliases": (r"PML[-:|/]?(?:RARA|RARalpha)",), "disease": "acute promyelocytic leukemia", "disease_aliases": (r"acute promyelocytic leu[ck]emia", r"\bAPL\b")},
    {"key": "COL1A1PDGFB", "fusion": "COL1A1|PDGFB", "fusion_aliases": (r"COL1A1[-:|/]?PDGFB",), "disease": "dermatofibrosarcoma protuberans", "disease_aliases": (r"dermatofibrosarcoma protuberans", r"\bDFSP\b")},
    {"key": "MYBNFIB", "fusion": "MYB|NFIB", "fusion_aliases": (r"MYB[-:|/]?NFIB",), "disease": "adenoid cystic carcinoma", "disease_aliases": (r"adenoid cystic carcinoma",)},
)

NEGATION = re.compile(r"\b(?:no|not|negative|absence|absent|excluded|without)\b", re.I)
RISK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("NEGATION_OR_EXCLUSION_CUE", NEGATION),
    ("COMPARISON_OR_HISTORICAL_CUE", re.compile(r"\b(?:identical to that found|previously|reported in|compared with)\b", re.I)),
    ("MODEL_OR_CELL_LINE_CUE", re.compile(r"\b(?:cell line|cell lines|in vitro|mouse|xenograft|pluripotent)\b", re.I)),
)


def normalize_fusion(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def object_key(row: dict[str, Any]) -> str:
    raw = str(row.get("object_id") or row.get("object_text") or "").strip()
    if not raw:
        return ""
    if row.get("object_id"):
        return raw
    return "text:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def matches_any(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def risk_flags(sentence: str, title: str) -> list[str]:
    whole = f"{sentence}\n{title}"
    return [name for name, pattern in RISK_RULES if pattern.search(whole)]


def select_candidates(rows: list[dict[str, Any]], targets: tuple[dict[str, Any], ...] = TARGETS) -> list[dict[str, Any]]:
    """Select at most one conservative candidate for each configured target.

    Input records are raw read-only Neo4j rows.  The article-support filter is
    performed on the exact normalized conclusion key so the counterfactual
    experiment has a meaningful one-paper removal condition.
    """
    by_key = {target["key"]: target for target in targets}
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        target = by_key.get(normalize_fusion(str(row.get("fusion") or "")))
        sentence = str(row.get("evidence_sentence") or "").strip()
        if not target or not sentence or not object_key(row):
            continue
        if not matches_any(sentence, target["fusion_aliases"]):
            continue
        if not matches_any(sentence, target["disease_aliases"]):
            continue
        # Strong negation is never machine-admitted.  Other uncertainty is
        # retained as an explicit review flag rather than silently discarded.
        if NEGATION.search(sentence):
            continue
        group_key = (target["fusion"], str(row.get("predicate") or ""), object_key(row))
        grouped[group_key].append({**row, "_target": target})

    selected: list[dict[str, Any]] = []
    for (_, predicate, target_object), members in grouped.items():
        article_ids = {str(row.get("article_id") or row.get("canonical_id") or row.get("pmid") or row.get("doi") or "") for row in members}
        article_ids.discard("")
        if predicate != "DETECTED_IN" or len(article_ids) != 1:
            continue
        row = sorted(members, key=lambda item: str(item.get("claim_id") or ""))[0]
        target = row["_target"]
        article_id = next(iter(article_ids))
        claim = {
            "claim_id": str(row.get("claim_id") or ""),
            "article_id": article_id,
            "subject_id": target["fusion"],
            "predicate": "DETECTED_IN",
            "object_id": target_object,
            "object_text": str(row.get("object_text") or "").strip(),
            "polarity": "AFFIRMED",
            "graph_layer": PRIMARY,
            "evidence_sentence": str(row.get("evidence_sentence") or "").strip(),
        }
        selected.append({
            "id": "real-" + target["key"].lower(),
            "review_status": REVIEW_STATUS,
            "source_kind": "REAL_GRAPH_MACHINE_PREANNOTATED",
            "machine_admission": {
                "criteria": ["PRIMARY_EVIDENCE", "AFFIRMED", "DETECTED_IN", "fusion_and_disease_in_same_evidence_sentence", "single_article_support_for_exact_target"],
                "risk_flags": risk_flags(claim["evidence_sentence"], str(row.get("title") or "")),
            },
            "target": {"subject_id": target["fusion"], "predicate": "DETECTED_IN", "object_id": target_object, "display_object": target["disease"]},
            "expected_status": "PRIMARY",
            "expected_primary_article_ids": [article_id],
            "counterfactual_remove_article_id": article_id,
            "source": {"article_id": article_id, "pmid": row.get("pmid"), "doi": row.get("doi"), "title": row.get("title"), "claim_id": claim["claim_id"], "evidence_sentence": claim["evidence_sentence"]},
            "claims": [claim],
            "conflict_injection": {**claim, "claim_id": "synthetic-conflict:" + claim["claim_id"], "article_id": "synthetic:conflict:" + claim["claim_id"], "polarity": "NEGATED", "evidence_sentence": "Synthetic reversed assertion used only in isolated conflict-injection testing."},
        })

    # Exactly one per fusion; prefer fewer risk flags and a deterministic DOI/PMID tie-break.
    per_fusion: dict[str, dict[str, Any]] = {}
    for case in sorted(selected, key=lambda item: (len(item["machine_admission"]["risk_flags"]), str(item["source"].get("pmid") or ""), item["id"])):
        per_fusion.setdefault(case["target"]["subject_id"], case)
    return list(per_fusion.values())


def review_markdown(cases: list[dict[str, Any]]) -> str:
    lines = [
        "# 真实文献候选包：人工签核表", "",
        "> 本文件由机器从 PRIMARY_EVIDENCE 只读生成；它不是人工金标准。每例需由两位独立复核者判定。", "",
        "| Case | 融合—疾病 | PMID / DOI | 机器风险标记 | 复核 A | 复核 B | 最终判定 |", "|---|---|---|---|---|---|---|",
    ]
    for case in cases:
        source, target = case["source"], case["target"]
        ref = f"PMID:{source.get('pmid') or '—'}; DOI:{source.get('doi') or '—'}"
        risks = ", ".join(case["machine_admission"]["risk_flags"]) or "none"
        lines.append(f"| {case['id']} | {target['subject_id']} — {target['display_object']} | {ref} | {risks} | ☐ accept / ☐ reject | ☐ accept / ☐ reject | pending |")
        lines.extend(["", f"**原文题目：** {source.get('title') or '—'}  ", f"**证据句：** {source.get('evidence_sentence') or '—'}  ", ""])
    lines.extend(["## 签核规则", "", "- 接受仅在融合、疾病和关系均由同一句原文直接支持，且非否定、比较、历史回顾、共病或模型外推时使用。", "- 两位复核不一致时标记 `ADJUDICATION_REQUIRED`；不要把该例写入论文金标准或生产事实层。", "- `synthetic-conflict` 仅服务于隔离实验，绝不回写 Neo4j。", ""])
    return "\n".join(lines)


QUERY = """
MATCH (a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity {entity_type:'fusion'})
WHERE c.graph_layer = $primary
  AND coalesce(c.polarity, 'AFFIRMED') = 'AFFIRMED'
  AND c.predicate = 'DETECTED_IN'
  AND replace(replace(replace(toUpper(coalesce(e.normalized_id, e.label)), '-', ''), '|', ''), ':', '') IN $fusion_keys
RETURN coalesce(e.normalized_id, e.label) AS fusion,
       c.claim_id AS claim_id, c.predicate AS predicate, c.object_text AS object_text, c.evidence_sentence AS evidence_sentence,
       a.article_id AS article_id, a.canonical_id AS canonical_id, a.pmid AS pmid, a.doi AS doi, a.title AS title
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-output", type=Path, required=True)
    parser.add_argument("--neo4j-uri", default=os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687"))
    parser.add_argument("--neo4j-username", default=os.environ.get("NEO4J_USERNAME", "neo4j"))
    parser.add_argument("--neo4j-database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    args = parser.parse_args()
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        raise SystemExit("NEO4J_PASSWORD is required; read it from the running data-API service environment.")
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_username, password))
    try:
        with driver.session(database=args.neo4j_database) as session:
            rows = [dict(record) for record in session.run(QUERY, primary=PRIMARY, fusion_keys=[target["key"] for target in TARGETS])]
    finally:
        driver.close()
    cases = select_candidates(rows)
    if len(cases) < 10:
        raise SystemExit(f"Only {len(cases)} strict candidates found; refusing to create an underspecified ten-case package.")
    cases = sorted(cases, key=lambda item: item["id"])[:10]
    generated = datetime.now(UTC).isoformat()
    for case in cases:
        case["generated_at"] = generated
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    args.review_output.parent.mkdir(parents=True, exist_ok=True)
    args.review_output.write_text(review_markdown(cases), encoding="utf-8")
    print(json.dumps({"generated_at": generated, "candidate_count": len(cases), "output": str(args.output), "review_output": str(args.review_output), "review_status": REVIEW_STATUS}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
