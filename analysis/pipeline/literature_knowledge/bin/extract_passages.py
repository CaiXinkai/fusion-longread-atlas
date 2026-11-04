#!/usr/bin/env python3
"""Turn parsed documents into traceable section/paragraph passages."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from common import read_jsonl, stable_id, write_jsonl


def section_type(title: str) -> str:
    value = title.lower()
    if "abstract" in value:
        return "ABSTRACT"
    if any(x in value for x in ("method", "material", "patient", "case presentation")):
        return "METHODS"
    if "result" in value:
        return "RESULTS"
    if any(x in value for x in ("discussion", "conclusion")):
        return "DISCUSSION"
    if any(x in value for x in ("introduction", "background")):
        return "INTRODUCTION"
    if title.startswith("page_"):
        return "PAGE"
    return "OTHER"


def paragraphs(text: str, max_chars: int = 3500) -> list[str]:
    blocks = [re.sub(r"\s+", " ", x).strip() for x in re.split(r"\n\s*\n|\n", text or "")]
    blocks = [x for x in blocks if x]
    result: list[str] = []
    for block in blocks:
        if len(block) <= max_chars:
            result.append(block)
            continue
        sentences = re.findall(r"[^.!?]+(?:[.!?]|$)", block)
        current = ""
        for sentence in sentences:
            sentence = sentence.strip()
            if current and len(current) + len(sentence) + 1 > max_chars:
                result.append(current)
                current = sentence
            else:
                current = f"{current} {sentence}".strip()
        if current:
            result.append(current)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parsed", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for article in read_jsonl(args.parsed):
        article_id = article["article_id"]
        units: list[tuple[str, str, str]] = []
        abstract = str(article.get("abstract") or "").strip()
        if abstract:
            units.append(("Abstract", "ABSTRACT", abstract))
        sections = article.get("sections") or []
        if sections:
            for section in sections:
                title = str(section.get("title") or "body").strip()
                units.append((title, section_type(title), str(section.get("text") or "")))
        elif article.get("text") and str(article.get("text")).strip() != abstract:
            units.append(("Full text", "OTHER", str(article["text"])))
        ordinal = 0
        for title, kind, text in units:
            for paragraph_index, value in enumerate(paragraphs(text)):
                passage_id = stable_id("passage", article_id, ordinal, title, value)
                rows.append({
                    "passage_id": passage_id, "article_id": article_id,
                    "ordinal": ordinal, "section_name": title, "section_type": kind,
                    "paragraph_index": paragraph_index, "text": value,
                    "source_scope": "ABSTRACT" if kind == "ABSTRACT" else "FULL_TEXT",
                    "parser": article.get("parser"), "parser_version": article.get("parser_version"),
                })
                ordinal += 1
    write_jsonl(args.output, rows)
    print(f"passages={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
