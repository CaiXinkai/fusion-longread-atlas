from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

USER_AGENT = "fusion-literature-knowledge/0.1 (mailto:{email})"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_contact_email(email: str) -> None:
    if not email:
        return
    try:
        email.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("--email must be a real ASCII contact email; do not use the Chinese placeholder") from exc
    if "@" not in email or any(char.isspace() for char in email):
        raise ValueError("--email must be a valid contact email such as name@example.edu")


def stable_id(prefix: str, *values: object) -> str:
    raw = "\x1f".join(str(v or "") for v in values).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(raw).hexdigest()[:24]}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Malformed JSONL in {path} at line {line_number}: {exc}") from exc
    return rows


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent,
                                         prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temporary_name = handle.name
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)


def claim_dedup_key(claim: dict[str, Any]) -> tuple[str, ...]:
    """Return the validator-aligned semantic identity of a literature claim.

    Claim IDs identify extraction events.  They cannot prevent a model from
    emitting the same source-grounded assertion more than once from duplicate
    mentions or passages, so the knowledge-base contract deduplicates on the
    fields that define a claim's scientific meaning.
    """
    sentence = re.sub(r"\s+", " ", str(claim.get("evidence_sentence") or "")).strip().casefold()
    subject = str(claim.get("subject_id") or "").replace("--", "|").upper()
    return (
        str(claim.get("article_id") or ""), subject,
        str(claim.get("predicate") or ""), str(claim.get("polarity") or ""),
        str(claim.get("certainty") or ""), str(claim.get("discourse_role") or ""),
        str(claim.get("object_type") or ""), str(claim.get("object_id") or ""),
        str(claim.get("cancer_type") or ""), sentence,
    )


def claim_confidence(claim: dict[str, Any]) -> float:
    """Use the greatest available automatic confidence for deterministic ties."""
    for field in ("extractor_confidence", "neural_confidence"):
        try:
            return float(claim.get(field) or 0)
        except (TypeError, ValueError):
            continue
    return 0.0


def deduplicate_claims(claims: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the highest-confidence copy of each source-grounded claim.

    Equal-confidence records retain first-seen order, making the output stable
    and preserving the earliest source location as the canonical record.
    """
    unique: dict[tuple[str, ...], dict[str, Any]] = {}
    for claim in claims:
        key = claim_dedup_key(claim)
        current = unique.get(key)
        if current is None or claim_confidence(claim) > claim_confidence(current):
            unique[key] = claim
    return list(unique.values())


def request(url: str, email: str = "", accept: str = "application/json", retries: int = 4) -> tuple[bytes, dict[str, str]]:
    headers = {"Accept": accept, "User-Agent": USER_AGENT.format(email=email or "not-provided")}
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
                return response.read(), {k.lower(): v for k, v in response.headers.items()}
        except urllib.error.HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt + 1 == retries:
                raise
            time.sleep(2 ** attempt)
        except urllib.error.URLError:
            if attempt + 1 == retries:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("request retries exhausted")


def url_with_query(base: str, **params: object) -> str:
    return base + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
