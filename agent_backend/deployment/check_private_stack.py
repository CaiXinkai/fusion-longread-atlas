"""Check the three private services without printing secrets or internal paths."""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from local_service_url import validate_loopback_http_url


ALLOWED = {
    "agent": {"http://127.0.0.1:18000", "http://localhost:18000"},
    "data_api": {"http://127.0.0.1:18100", "http://localhost:18100"},
    "ollama": {"http://127.0.0.1:11434", "http://localhost:11434"},
}


def fetch_json(url: str, headers: dict[str, str] | None = None, timeout: float = 10) -> dict:
    with urlopen(Request(url, headers=headers or {}, method="GET"), timeout=timeout) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise RuntimeError("Service returned a non-object response")
    return payload


def main() -> int:
    bases = {
        "agent": os.getenv("AGENT_URL", "http://127.0.0.1:18000").rstrip("/"),
        "data_api": os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100").rstrip("/"),
        "ollama": os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
    }
    for name, base in bases.items():
        try:
            # Data-API port is locally configurable (the current private
            # deployment uses 18101); unlike agent/Ollama it must not be
            # restricted to the historical default port 18100.
            allowed = (
                validate_loopback_http_url(base, "Data API")
                if name == "data_api" else base in ALLOWED[name]
            )
        except ValueError:
            allowed = False
        if not allowed:
            print(json.dumps({"status": "failed", "service": name, "reason": "non_loopback_url"}))
            return 2
    token = os.getenv("DATA_API_TOKEN", "")
    headers = {"X-Internal-Token": token} if token else {}
    checks = (
        ("data_api", bases["data_api"] + "/api/ready", headers, 30),
        ("ollama", bases["ollama"] + "/api/tags", {}, 10),
        ("agent", bases["agent"] + "/api/ready", {}, 45),
    )
    results = []
    for name, url, request_headers, timeout in checks:
        try:
            payload = fetch_json(url, request_headers, timeout=timeout)
            ok = (
                isinstance(payload.get("models"), list)
                if name == "ollama"
                else payload.get("ready", payload.get("status")) in {True, "ok", "ready"}
            )
            results.append({"service": name, "ok": bool(ok)})
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError, json.JSONDecodeError):
            results.append({"service": name, "ok": False})
    passed = all(item["ok"] for item in results)
    print(json.dumps({"status": "passed" if passed else "failed", "services": results}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
