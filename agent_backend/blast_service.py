"""Bounded local BLAST+ service for the published fusion RNA sequence release."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


ROOT = Path(__file__).resolve().parents[1]
BLAST_ROOT = Path(os.getenv("FUSION_BLAST_ROOT", ROOT / "runtime" / "blast"))
BLAST_DB = Path(os.getenv("FUSION_BLAST_DB", BLAST_ROOT / "current" / "fusion_isoforms"))
BLAST_MANIFEST = Path(os.getenv("FUSION_BLAST_MANIFEST", BLAST_ROOT / "current" / "manifest.json"))
BLASTN = os.getenv("FUSION_BLASTN", "blastn")
MAX_QUERY_LENGTH = int(os.getenv("FUSION_BLAST_MAX_QUERY", "10000"))
TIMEOUT_SECONDS = float(os.getenv("FUSION_BLAST_TIMEOUT", "15"))
MAX_OUTPUT_BYTES = int(os.getenv("FUSION_BLAST_MAX_OUTPUT", "2000000"))
BLAST_THREADS = max(1, min(4, int(os.getenv("FUSION_BLAST_THREADS", "1"))))
_SEMAPHORE = asyncio.Semaphore(max(1, int(os.getenv("FUSION_BLAST_CONCURRENCY", "2"))))
_NUCLEOTIDES = re.compile(r"^[ACGTRYSWKMBDHVN]+$")
_FIELDS = (
    "sseqid pident length qcovhsp evalue bitscore qstart qend sstart send "
    "qlen slen mismatch gapopen qseq sseq"
)

router = APIRouter(prefix="/api/sequence", tags=["sequence"])
LOGGER = logging.getLogger("fusion_agent.blast")


class BlastRequest(BaseModel):
    sequence: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH + 2048)
    max_hits: int = Field(default=20, ge=1, le=100)


def normalize_query(value: str) -> str:
    lines = [line.strip() for line in value.strip().splitlines() if line.strip()]
    sequence = "".join(line for line in lines if not line.startswith(">"))
    sequence = re.sub(r"\s+", "", sequence).upper().replace("U", "T")
    if len(sequence) < 20:
        raise ValueError("Query must contain at least 20 nucleotide bases.")
    if len(sequence) > MAX_QUERY_LENGTH:
        raise ValueError(f"Query exceeds the {MAX_QUERY_LENGTH}-base limit.")
    if not _NUCLEOTIDES.fullmatch(sequence):
        raise ValueError("Query contains characters outside the IUPAC nucleotide alphabet.")
    return sequence


@lru_cache(maxsize=1)
def load_manifest() -> dict:
    try:
        manifest = json.loads(BLAST_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("The published BLAST database manifest is unavailable.") from exc
    database_files = manifest.get("database_files")
    subjects = manifest.get("subjects")
    if (
        manifest.get("database_type") != "nucl"
        or not isinstance(manifest.get("release_id"), str)
        or not manifest["release_id"].strip()
        or not isinstance(database_files, list)
        or not database_files
        or not all(isinstance(name, str) and Path(name).name == name for name in database_files)
        or not isinstance(subjects, dict)
    ):
        raise RuntimeError("The BLAST database manifest is invalid.")
    return manifest


def database_ready(manifest: dict) -> bool:
    """Require every versioned database artifact declared by the builder."""
    return all((BLAST_DB.parent / name).is_file() for name in manifest["database_files"])


def _parse_output(stdout: str, subjects: dict[str, dict]) -> list[dict]:
    hits = []
    for line in stdout.splitlines():
        columns = line.split("\t")
        if len(columns) != 16:
            continue
        sid, pident, length, qcov, evalue, bitscore, qs, qe, ss, se, qlen, slen, mismatch, gaps, qseq, sseq = columns
        meta = subjects.get(sid, {})
        hits.append({
            "subject_id": sid, "fusion": meta.get("fusion"), "pair_id": meta.get("pair_id"),
            "sample_id": meta.get("sample_id"),
            "sequence_id": meta.get("sequence_id"),
            "identity": float(pident), "alignment_length": int(length),
            "query_coverage": float(qcov), "evalue": float(evalue), "bit_score": float(bitscore),
            "orientation": "+" if int(ss) <= int(se) else "-",
            "query_start": int(qs), "query_end": int(qe), "subject_start": int(ss),
            "subject_end": int(se), "query_length": int(qlen), "subject_length": int(slen),
            "mismatches": int(mismatch), "gap_opens": int(gaps),
            "query_alignment": qseq, "subject_alignment": sseq,
        })
    return hits


def _run_blast(sequence: str, max_hits: int, manifest: dict) -> list[dict]:
    task = "blastn-short" if len(sequence) < 50 else "megablast"
    command = [
        BLASTN, "-task", task, "-db", str(BLAST_DB), "-query", "-",
        "-strand", "both", "-max_target_seqs", str(max_hits),
        "-max_hsps", "1", "-num_threads", str(BLAST_THREADS),
        "-outfmt", f"6 {_FIELDS}",
    ]
    try:
        with tempfile.TemporaryDirectory(prefix="fusion-blast-query-") as workdir:
            completed = subprocess.run(
                command, input=f">query\n{sequence}\n", text=True, capture_output=True,
                timeout=TIMEOUT_SECONDS, check=False, shell=False, cwd=workdir,
            )
    except FileNotFoundError as exc:
        raise RuntimeError("BLAST+ is not installed or FUSION_BLASTN is invalid.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("BLAST search exceeded the server time limit.") from exc
    if completed.returncode:
        raise RuntimeError("BLAST search failed; inspect the private service log.")
    if len(completed.stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
        raise RuntimeError("BLAST output exceeded the server safety limit.")
    return _parse_output(completed.stdout, manifest.get("subjects", {}))


@router.get("/blast/status")
def blast_status() -> dict:
    try:
        manifest = load_manifest()
    except RuntimeError as exc:
        return {"ready": False, "reason": str(exc)}
    executable_ready = Path(BLASTN).is_file() if Path(BLASTN).is_absolute() else shutil.which(BLASTN) is not None
    db_ready = database_ready(manifest)
    return {
        "ready": executable_ready and db_ready,
        "executable_ready": executable_ready, "database_ready": db_ready,
        "release_id": manifest["release_id"], "built_at": manifest.get("built_at"),
        "sequence_count": manifest.get("sequence_count"), "max_query_length": MAX_QUERY_LENGTH,
        "threads_per_query": BLAST_THREADS,
    }


@router.post("/blast")
async def blast(request: BlastRequest) -> dict:
    try:
        sequence = normalize_query(request.sequence)
        manifest = load_manifest()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    async with _SEMAPHORE:
        try:
            hits = await asyncio.to_thread(_run_blast, sequence, request.max_hits, manifest)
        except TimeoutError as exc:
            LOGGER.warning("blast_timeout query_length=%d", len(sequence))
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except RuntimeError as exc:
            LOGGER.exception("blast_failed query_length=%d", len(sequence))
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"program": "blastn", "release_id": manifest["release_id"], "query_length": len(sequence), "hits": hits}
