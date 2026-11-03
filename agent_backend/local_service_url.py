"""Validation for configurable loopback-only internal service URLs."""
from __future__ import annotations

from urllib.parse import urlsplit


def validate_loopback_http_url(value: str, service: str = "internal service") -> str:
    base = value.rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or parsed.port is None or not 1 <= parsed.port <= 65535):
        raise ValueError(f"{service} must be an explicit loopback HTTP URL")
    return base
