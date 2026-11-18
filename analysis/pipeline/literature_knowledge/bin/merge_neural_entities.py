#!/usr/bin/env python3
"""Merge rule-derived context entities with neural-symbolic fusion mentions."""
from __future__ import annotations

import argparse
from pathlib import Path

from common import read_jsonl, write_jsonl


def merge(rows: list[dict], key: str) -> list[dict]:
    return list({str(row[key]): row for row in rows}.values())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--mentions", type=Path, required=True)
    parser.add_argument("--neural-entities", type=Path, required=True)
    parser.add_argument("--neural-mentions", type=Path, required=True)
    parser.add_argument("--entities-output", type=Path, required=True)
    parser.add_argument("--mentions-output", type=Path, required=True)
    args = parser.parse_args()
    entities = merge(read_jsonl(args.entities) + read_jsonl(args.neural_entities), "entity_id")
    mentions = merge(read_jsonl(args.mentions) + read_jsonl(args.neural_mentions), "mention_id")
    write_jsonl(args.entities_output, entities)
    write_jsonl(args.mentions_output, mentions)
    print(f"entities={len(entities)} mentions={len(mentions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
