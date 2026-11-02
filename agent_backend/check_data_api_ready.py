"""Private startup probe that never places DATA_API_TOKEN in process arguments."""
from __future__ import annotations

import json
import os
from urllib.request import Request, urlopen


def main() -> int:
    base = os.getenv("FUSION_DATA_API_URL", "http://127.0.0.1:18100").rstrip("/")
    if base not in {"http://127.0.0.1:18100", "http://localhost:18100"}:
        raise SystemExit("Data API must remain on localhost")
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
