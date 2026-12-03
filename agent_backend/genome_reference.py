"""Read-only, range-aware access to the configured genome reference."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse


router = APIRouter(prefix="/api/genome", tags=["genome-browser"])
_RANGE = re.compile(r"bytes=(\d*)-(\d*)$")
_CHUNK_SIZE = 1024 * 1024


def reference_path() -> Path:
    value = os.getenv("FUSION_GENOME_REFERENCE", "").strip()
    if not value:
        raise HTTPException(status_code=503, detail="Genome reference is not configured.")
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise HTTPException(status_code=503, detail="Configured genome reference is unavailable.")
    return path


def requested_path(kind: str) -> Path:
    reference = reference_path()
    path = reference if kind == "fasta" else Path(f"{reference}.fai")
    if not path.is_file():
        raise HTTPException(status_code=503, detail="Genome reference index is unavailable.")
    return path


def byte_range(value: str | None, size: int) -> tuple[int, int] | None:
    if not value:
        return None
    match = _RANGE.fullmatch(value.strip())
    if not match:
        raise HTTPException(status_code=416, detail="Only one explicit byte range is supported.")
    first, last = match.groups()
    if not first and not last:
        raise HTTPException(status_code=416, detail="Invalid byte range.")
    if first:
        start = int(first)
        end = int(last) if last else size - 1
    else:
        length = int(last)
        if length <= 0:
            raise HTTPException(status_code=416, detail="Invalid byte range.")
        start, end = max(0, size - length), size - 1
    if start >= size or start > end:
        raise HTTPException(status_code=416, detail="Byte range is outside the reference.")
    return start, min(end, size - 1)


def chunks(path: Path, start: int, end: int) -> Iterator[bytes]:
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = end - start + 1
        while remaining:
            block = handle.read(min(_CHUNK_SIZE, remaining))
            if not block:
                break
            remaining -= len(block)
            yield block


@router.api_route("/reference.fa", methods=["GET", "HEAD"])
@router.api_route("/reference.fa.fai", methods=["GET", "HEAD"])
def genome_reference(request: Request) -> Response:
    path = requested_path("index" if request.url.path.endswith(".fai") else "fasta")
    size = path.stat().st_size
    selected = byte_range(request.headers.get("range"), size)
    start, end = selected or (0, size - 1)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Cache-Control": "private, max-age=3600",
    }
    status = 200
    if selected:
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers, media_type="text/plain")
    return StreamingResponse(chunks(path, start, end), status_code=status, headers=headers, media_type="text/plain")
