#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, stable_id, write_jsonl

FUSION_PATTERN = re.compile(r"\b([A-Z][A-Z0-9]{1,14})\s*(?:-|::|/)[\s]*([A-Z][A-Z0-9]{1,14})\b")
PATHWAY_PATTERN = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9 /+\-]{2,60}?(?:pathway|signaling|cascade))\b", re.I)
FUSION_TERMS = re.compile(r"\b(fusion (?:gene|RNA|transcript)|chimeric (?:RNA|transcript)|gene fusion)\b", re.I)
RELATION_WORDS = re.compile(r"\b(activate[sd]?|inhibit[sed]*|suppress(?:es|ed)?|drive[sd]?|mediate[sd]?|participate[sd]?|involve[sd]?|associate[sd]?)\b", re.I)


def load_genes(path: Path) -> dict[str, dict]:
    genes = {}; alias_candidates = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            symbol = row["symbol"].strip().upper()
            genes[symbol] = {"symbol": symbol, "gene_type": row.get("gene_type", "unknown"),
                             "standard_id": row.get("standard_id") or None, "aliases": row.get("aliases", "")}
            for alias in row.get("aliases", "").split("|"):
                if alias.strip(): alias_candidates.setdefault(alias.strip().upper(), set()).add(symbol)
    for alias, symbols in alias_candidates.items():
        if len(symbols) == 1 and alias not in genes:
            genes[alias] = genes[next(iter(symbols))]
    return genes


def sentences(text: str) -> list[tuple[int, str]]:
    result = []
    for match in re.finditer(r"[^.!?\n]+(?:[.!?]|$)", text):
        value = match.group(0).strip()
        if value: result.append((match.start(), value))
    return result


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--parsed", type=Path, required=True)
    ap.add_argument("--gene-dictionary", type=Path, required=True); ap.add_argument("--entities", type=Path, required=True)
    ap.add_argument("--mentions", type=Path, required=True); ap.add_argument("--relations", type=Path, required=True); args = ap.parse_args()
    genes = load_genes(args.gene_dictionary); canonical = {v["symbol"]: v for v in genes.values()}
    entities: dict[str, dict] = {}; mentions = []; relations = []
    for article in read_jsonl(args.parsed):
        text = " ".join([article.get("title", ""), article.get("abstract", ""), article.get("text", "")])
        seen_mentions = set()
        for offset, sentence in sentences(text):
            upper = sentence.upper(); sentence_entities = []
            for match in re.finditer(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9-]{1,20})(?![A-Za-z0-9])", sentence):
                surface = match.group(1)
                # Approved human symbols are uppercase. Case-insensitive lookup
                # turns ordinary words such as "was", "met" and "set" into
                # false gene mentions (WAS, MET, SET), especially with full HGNC.
                if surface != surface.upper():
                    continue
                token = surface.upper()
                gene = genes.get(token)
                if gene:
                    symbol = gene["symbol"]
                    eid = stable_id("gene", symbol); entities[eid] = {"entity_id": eid, "entity_type": "gene", "label": symbol,
                        "normalized_id": gene["standard_id"], "attributes": {"gene_type": gene["gene_type"]}}
                    key = (article["article_id"], eid, offset + match.start(), offset + match.end())
                    if key not in seen_mentions:
                        mentions.append({"mention_id": stable_id("mention", *key), "article_id": article["article_id"],
                            "entity_id": eid, "surface_text": match.group(0), "start": key[2], "end": key[3],
                            "sentence": sentence, "extractor": "dictionary_rules/0.1", "confidence": 0.98})
                        seen_mentions.add(key)
                    sentence_entities.append((eid, symbol, match.start()))
            pathways = []
            for match in PATHWAY_PATTERN.finditer(sentence):
                label = match.group(1).strip(); eid = stable_id("pathway", label.lower())
                entities[eid] = {"entity_id": eid, "entity_type": "pathway", "label": label,
                                 "normalized_id": None, "attributes": {"normalization_status": "unmapped_text"}}
                pathways.append((eid, label, match.start()))
                key = (article["article_id"], eid, offset + match.start(), offset + match.end())
                if key not in seen_mentions:
                    mentions.append({"mention_id": stable_id("mention", *key), "article_id": article["article_id"],
                        "entity_id": eid, "surface_text": match.group(0), "start": key[2], "end": key[3],
                        "sentence": sentence, "extractor": "dictionary_rules/0.1", "confidence": 0.75}); seen_mentions.add(key)
            for match in FUSION_PATTERN.finditer(sentence):
                left, right = match.group(1).upper(), match.group(2).upper()
                if left not in genes or right not in genes or not FUSION_TERMS.search(sentence): continue
                left, right = genes[left]["symbol"], genes[right]["symbol"]; label = f"{left}--{right}"
                eid = stable_id("fusion", left, right); entities[eid] = {"entity_id": eid, "entity_type": "fusion",
                    "label": label, "normalized_id": label, "attributes": {"left_gene": left, "right_gene": right}}
                key = (article["article_id"], eid, offset + match.start(), offset + match.end())
                mentions.append({"mention_id": stable_id("mention", *key), "article_id": article["article_id"],
                    "entity_id": eid, "surface_text": match.group(0), "start": key[2], "end": key[3],
                    "sentence": sentence, "extractor": "fusion_rules/0.1", "confidence": 0.92})
                for gene_symbol, role in ((left, "HAS_5P_PARTNER"), (right, "HAS_3P_PARTNER")):
                    gid = stable_id("gene", gene_symbol)
                    partner = canonical[gene_symbol]
                    entities[gid] = {"entity_id": gid, "entity_type": "gene", "label": gene_symbol,
                                     "normalized_id": partner["standard_id"],
                                     "attributes": {"gene_type": partner["gene_type"]}}
                    relations.append({"relation_id": stable_id("relation", article["article_id"], eid, role, gid, sentence),
                        "article_id": article["article_id"], "subject_id": eid, "predicate": role, "object_id": gid,
                        "sentence": sentence, "extractor": "fusion_rules/0.1", "confidence": 0.95})
            if RELATION_WORDS.search(sentence):
                for gid, _, _ in sentence_entities:
                    for pid, _, _ in pathways:
                        relations.append({"relation_id": stable_id("relation", article["article_id"], gid, "PARTICIPATES_IN", pid, sentence),
                            "article_id": article["article_id"], "subject_id": gid, "predicate": "PARTICIPATES_IN",
                            "object_id": pid, "sentence": sentence, "extractor": "relation_rules/0.1", "confidence": 0.65})
    # Repeated title/abstract/full-text fragments can yield the same evidence edge.
    # Stable IDs make deterministic de-duplication explicit before database import.
    relations = list({row["relation_id"]: row for row in relations}.values())
    mentions = list({row["mention_id"]: row for row in mentions}.values())
    write_jsonl(args.entities, entities.values()); write_jsonl(args.mentions, mentions); write_jsonl(args.relations, relations)
    print(f"Extracted {len(entities)} entities, {len(mentions)} mentions, {len(relations)} relations")
    return 0


if __name__ == "__main__": raise SystemExit(main())
