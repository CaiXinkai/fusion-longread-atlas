#!/usr/bin/env python3
"""Create a compact human-adjudication sheet from real evidence candidates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def render(primary_cases: list[dict[str, Any]], contrast_cases: list[dict[str, Any]]) -> str:
    lines = [
        "# Fusion evidence gold v1.0：人工裁决表",
        "",
        "> 本表将机器预标注转换为人工签核记录。请仅按所给原文判定，不参考系统现有网页标签。",
        "> `P` 项：主证据是否直接支持“融合—癌种”；`R` 项：所列片段是否应拒绝为该融合的直接癌种背景。",
        "",
        "## 回复格式",
        "",
        "```text",
        "P01=ACCEPT_PRIMARY",
        "P02=REJECT_PRIMARY",
        "R01=CONFIRM_REJECT",
        "R02=OVERRIDE_TO_PRIMARY",
        "```",
        "",
        "如无法确定，使用 `UNCERTAIN`；如需补充理由，附在等号后，如 `R03=CONFIRM_REJECT; ARMS 为检测方法`。",
        "",
        "## A. 主证据候选",
        "",
    ]
    for index, case in enumerate(sorted(primary_cases, key=lambda item: item["id"]), start=1):
        source, target = case["source"], case["target"]
        lines.extend([
            f"### P{index:02d} — `{case['id']}`",
            f"- 建议标签：`ACCEPT_PRIMARY`：{target['subject_id']} → {target['display_object']}",
            f"- 文献：{source.get('title') or '—'}",
            f"- 标识：PMID `{source.get('pmid') or '—'}`；DOI `{source.get('doi') or '—'}`",
            f"- 原文：{source.get('evidence_sentence') or '—'}",
            "",
        ])
    lines.extend(["## B. 已拒绝背景/错误关系候选", ""])
    for index, case in enumerate(sorted(contrast_cases, key=lambda item: item["id"]), start=1):
        target, rejected = case["target"], case["rejected_context"]
        lines.extend([
            f"### R{index:02d} — `{case['id']}`",
            f"- 主结论：{target['subject_id']} → {target['display_object']}",
            f"- 建议标签：`CONFIRM_REJECT`：不要将 `{rejected['label']}` 作为该融合的直接癌种背景",
            f"- 机器拒绝原因：`{rejected['reason_code']}`；原始 Claim：`{rejected['original_source_claim_id']}`",
            f"- 原文：{rejected['evidence_sentence']}",
            "",
        ])
    lines.extend([
        "## 形成金标准的规则",
        "",
        "- `ACCEPT_PRIMARY` 进入主证据层；`CONFIRM_REJECT` 进入拒绝关系层（仅审计/对抗测试，不进入生产事实层）。",
        "- `UNCERTAIN` 和不一致的标注保留为待裁决，不能计入最终性能指标。",
        "- 本轮签核完成后，将生成不可变的 `fusion-evidence-gold-v1.0`、决策记录及数据卡。",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--contrast", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    primary, contrast = read_jsonl(args.primary), read_jsonl(args.contrast)
    if len(primary) < 10 or len(contrast) < 10:
        raise SystemExit("Need at least ten real primary and ten rejected-context candidates.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(primary[:10], contrast[:10]), encoding="utf-8")
    print(json.dumps({"primary_tasks": 10, "rejected_context_tasks": 10, "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
