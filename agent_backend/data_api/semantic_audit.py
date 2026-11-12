"""Append-only, metadata-only audit records for semantic-plan executions."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _audit_path() -> Path | None:
    configured = os.getenv("SEMANTIC_QUERY_AUDIT_LOG", "").strip()
    if configured:
        return Path(configured).expanduser()
    # Enabled by default from the first semantic-plan execution.  Operators may
    # override the path, but a missing environment variable must not silently
    # disable the evidence trail.
    return Path(__file__).resolve().parents[2] / "results" / "agent-audit" / "semantic-query-audit.jsonl"


def _runtime_audit_path() -> Path:
    """Return the privacy-preserving runtime audit path.

    This companion log records routing and recovery behaviour for *all* Agent
    turns.  Unlike the semantic-plan log it deliberately contains neither the
    question text, answer text nor result rows, so it can be used to prioritize
    the next catalog/source adapter without becoming a copy of user data.
    """
    configured = os.getenv("SEMANTIC_RUNTIME_AUDIT_LOG", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "results" / "agent-audit" / "semantic-runtime-audit.jsonl"


def question_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def write_audit_event(event: dict[str, Any]) -> None:
    """Write an audit event without raw user text or result rows.

    Audit failure must never silently turn a successful scientific query into a
    success: callers receive an explicit ``audit_written`` signal and can make
    deployment policy decide whether that is acceptable.
    """
    path = _audit_path()
    if path is None:
        return
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "schema": "pc-fria.semantic-plan-audit.v1",
        **event,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n")


def write_runtime_audit_event(event: dict[str, Any]) -> None:
    """Append an Agent runtime event without raw user or scientific content."""
    path = _runtime_audit_path()
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "schema": "pc-fria.semantic-runtime-audit.v1",
        **event,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n")
