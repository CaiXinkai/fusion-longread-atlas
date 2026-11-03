"""Private startup probe that never places DATA_API_TOKEN in process arguments."""
from __future__ import annotations

import json
import os
from urllib.request import Request, urlopen

from local_service_url import validate_loopback_http_url


def main() -> int:
    try:
        base = validate_loopback_http_url(
            os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100"), "Data API"
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    token = os.getenv("DATA_API_TOKEN", "")
    if not token:
        raise SystemExit("DATA_API_TOKEN is not set")
    request = Request(
        base + "/api/ready",
        headers={"X-Internal-Token": token},
        method="GET",
    )
    with urlopen(request, timeout=float(os.getenv("DATA_API_READY_TIMEOUT", "30"))) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get("ready") is not True:
        raise SystemExit("Data API is not ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
