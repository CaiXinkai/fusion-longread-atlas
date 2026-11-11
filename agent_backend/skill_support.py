"""Shared HTTP and CLI helpers for reviewed Fusion Agent Skill scripts."""
from __future__ import annotations

import json
import os
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from local_service_url import validate_loopback_http_url


def call_data_api(
    method: str,
    path: str,
    *,
    query: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if method not in {"GET", "POST"} or not path.startswith("/api/v1/") or "://" in path:
        raise ValueError("Only reviewed internal read-only API paths are allowed")
    base = validate_loopback_http_url(
        os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Fusion data API"
    )
    url = base + path
    if query:
        clean_query = {key: value for key, value in query.items() if value is not None and value != ""}
        if clean_query:
            url += "?" + urlencode(clean_query)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    token = os.getenv("DATA_API_TOKEN", "")
    if token:
        headers["X-Internal-Token"] = token
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=payload, headers=headers, method=method)
    try:
        # The reviewed semantic-query Skill is permitted to run for up to 90 seconds.
        # Keep the client-side API wait aligned with that contract: the old 20-second
        # default made an otherwise healthy Data API result look like an Agent failure.
        with urlopen(request, timeout=float(os.getenv("SKILL_API_TIMEOUT", "90"))) as response:
            result = json.load(response)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise RuntimeError(f"Data API returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError("Cannot connect to the local Fusion data API") from exc
    if not isinstance(result, dict) or "data" not in result or "meta" not in result:
        raise RuntimeError("Data API returned an invalid response envelope")
    return result


def emit(result: dict[str, Any]) -> None:
    json.dump(result, sys.stdout, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write("\n")
