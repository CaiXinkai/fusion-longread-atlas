#!/usr/bin/env python3
"""Collect auditable open-access pathology figure evidence.

This extractor intentionally stores figure captions and stable source links,
not copied publisher artwork.  An H&E image supports morphology only; a fusion
link is marked ``CAPTION_EXPLICIT`` only when the caption itself names the
fusion.  Otherwise an image from an article that mentions a fusion remains an
``ARTICLE_LEVEL_ONLY`` candidate for human review.
"""
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, stable_id, write_jsonl


HISTOPATHOLOGY = re.compile(
    r"\b(?:h\s*&\s*e|h\.?\s*and\s*e\.?|hematoxylin\s*(?:and|&)\s*eosin|"
    r"haematoxylin\s*(?:and|&)\s*eosin|histopatholog(?:y|ical)|histolog(?:y|ical))\b",
    re.IGNORECASE,
)
H_AND_E = re.compile(
    r"\b(?:h\s*&\s*e|h\.?\s*and\s*e\.?|hematoxylin\s*(?:and|&)\s*eosin|"
    r"haematoxylin\s*(?:and|&)\s*eosin)\b",
    re.IGNORECASE,
)
CASE_CONTEXT = re.compile(
    r"\b(?:case\s+report|patient|specimen|biopsy|resection|tumou?r\s+tissue|surgical)\b",
    re.IGNORECASE,
)


def clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def local_name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def first_text(node: ET.Element, name: str) -> str:
    child = next((item for item in node.iter() if local_name(item) == name), None)
    return clean("".join(child.itertext())) if child is not None else ""


def graphic_locator(node: ET.Element) -> str | None:
    graphic = next((item for item in node.iter() if local_name(item) == "graphic"), None)
    if graphic is None:
        return None
    for key, value in graphic.attrib.items():
        if key.rsplit("}", 1)[-1] == "href" and clean(value):
            return clean(value)
    return None


def fusion_pattern(fusion: dict) -> re.Pattern[str]:
    fusion_id = str(fusion.get("normalized_id") or fusion.get("label") or "").replace("--", "|")
    parts = fusion_id.split("|", 1)
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"Fusion entity has no two-gene identifier: {fusion!r}")
    left, right = parts
    aliases = {"EWSR1": ("EWS",), "FLI1": ("FLI-1",), "ABL1": ("ABL",)}
    left_values = (left, *aliases.get(left.upper(), ()))
    right_values = (right, *aliases.get(right.upper(), ()))
    return re.compile(
        rf"(?<![A-Za-z0-9])(?:{'|'.join(re.escape(value) for value in left_values)})"
        rf"\s*(?:--|::|:|[-/])\s*(?:{'|'.join(re.escape(value) for value in right_values)})(?![A-Za-z0-9])",
        re.IGNORECASE,
    )


def figure_source_url(article: dict, manifest: dict, figure_id: str) -> str | None:
    pmcid = clean(article.get("pmcid") or manifest.get("pmcid"))
    if pmcid:
        return f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/#{figure_id}"
    return clean(article.get("record_url")) or None


def extract_article_figures(article: dict, manifest: dict, document: Path, fusions: list[dict]) -> list[dict]:
    if document.suffix.lower() != ".xml":
        return []
    root = ET.parse(document).getroot()
    patterns = {fusion["entity_id"]: fusion_pattern(fusion) for fusion in fusions}
    rows: list[dict] = []
    for index, figure in enumerate((node for node in root.iter() if local_name(node) == "fig"), start=1):
        caption = first_text(figure, "caption")
        if not caption or not HISTOPATHOLOGY.search(caption):
            continue
        figure_id = clean(figure.attrib.get("id")) or f"fig-{index}"
        fusion_ids = [entity_id for entity_id, pattern in patterns.items() if pattern.search(caption)]
        status = "CAPTION_EXPLICIT" if fusion_ids else "ARTICLE_LEVEL_ONLY"
        # An article-level candidate is only useful when the article itself
        # contains a fusion mention.  It is never promoted to same-sample
        # evidence by this extractor.
        if not fusion_ids:
            fusion_ids = [fusion["entity_id"] for fusion in fusions]
        if not fusion_ids:
            continue
        image_id = stable_id("case-image", article["article_id"], figure_id, caption)
        rows.append({
            "image_id": image_id,
            "article_id": article["article_id"],
            "figure_id": figure_id,
            "figure_label": first_text(figure, "label") or figure_id,
            "caption": caption,
            "image_modality": "H_AND_E" if H_AND_E.search(caption) else "HISTOPATHOLOGY_OTHER",
            "case_context": "CASE_CONTEXT_REPORTED" if CASE_CONTEXT.search(caption) else "CASE_CONTEXT_UNCLEAR",
            "same_sample_fusion_status": status,
            "source_url": figure_source_url(article, manifest, figure_id),
            "media_locator": graphic_locator(figure),
            # Daily PubMed discovery records do not include PMC license
            # metadata.  The acquisition manifest is the authoritative
            # source after Europe PMC resolves a licensed OA JATS document.
            "license": manifest.get("license") or article.get("license"),
            "source_scope": "OPEN_ACCESS_FULL_TEXT",
            "review_status": "AUTO_CANDIDATE",
            "fusion_entity_ids": fusion_ids,
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--articles", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--documents", type=Path, required=True)
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--mentions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    articles = {row["article_id"]: row for row in read_jsonl(args.articles)}
    manifests = {row["article_id"]: row for row in read_jsonl(args.manifest)}
    fusions = {row["entity_id"]: row for row in read_jsonl(args.entities) if row.get("entity_type") == "fusion"}
    article_fusions: dict[str, list[dict]] = defaultdict(list)
    for mention in read_jsonl(args.mentions):
        fusion = fusions.get(mention.get("entity_id"))
        if fusion is not None:
            article_fusions[mention["article_id"]].append(fusion)

    collected: list[dict] = []
    eligible_xml_documents = 0
    for article_id, mentioned_fusions in article_fusions.items():
        article, manifest = articles.get(article_id), manifests.get(article_id, {})
        local_path = manifest.get("local_path")
        if article is None or not local_path or not (manifest.get("license") or article.get("license")):
            continue
        document = args.documents / local_path
        if document.suffix.lower() == ".xml" and document.is_file():
            eligible_xml_documents += 1
            collected.extend(extract_article_figures(article, manifest, document, mentioned_fusions))
    write_jsonl(args.output, collected)
    print(f"Collected {len(collected)} open-access pathology figure candidates from {eligible_xml_documents} licensed JATS XML documents")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
