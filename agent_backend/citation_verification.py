"""Deterministic provenance checks for identifiers written in RAG answers.

The synthesis model may only cite DOI/PMID identifiers that occur in the
reviewed Skill outputs for its current turn.  This module deliberately checks
identifiers and DOI--PMID pairings without using another model call.
"""
from __future__ import annotations

import re
from typing import Any


DOI = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.IGNORECASE)
PMID = re.compile(r"\bPMID\s*[:：]?\s*(\d{5,10})\b", re.IGNORECASE)
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)", re.IGNORECASE)
RAW_HTTP_URL = re.compile(r"(?<![\w(])(https?://[^\s)>]+)", re.IGNORECASE)


def _normal_doi(value: Any) -> str:
    return str(value or "").strip().lower().rstrip(".,;，；)")


def _normal_pmid(value: Any) -> str:
    return str(value or "").strip()


def source_records(outputs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Collect only DOI/PMID pairs actually returned in this turn's outputs."""
    records: set[tuple[str, str]] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            doi, pmid = _normal_doi(value.get("doi")), _normal_pmid(value.get("pmid"))
            if doi or pmid:
                records.add((doi, pmid))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for output in outputs:
        visit(output.get("data") if isinstance(output, dict) else output)
    return sorted(records)


def _remove_pair(answer: str, doi: str, pmid: str) -> str:
    """Remove one local parenthetical DOI/PMID pair, not the scientific claim."""
    escaped_doi, escaped_pmid = re.escape(doi), re.escape(pmid)
    join = r"[^()\n]{0,80}?"
    patterns = (
        rf"[（(][^()\n]*?DOI\s*[:：]?\s*{escaped_doi}{join}PMID\s*[:：]?\s*{escaped_pmid}[^()\n]*?[）)]",
        rf"[（(][^()\n]*?PMID\s*[:：]?\s*{escaped_pmid}{join}DOI\s*[:：]?\s*{escaped_doi}[^()\n]*?[）)]",
    )
    for pattern in patterns:
        answer, count = re.subn(pattern, "", answer, count=1, flags=re.IGNORECASE)
        if count:
            return answer
    # A non-parenthetical pairing is still unsafe.  Remove only the two labels.
    answer = re.sub(rf"\bDOI\s*[:：]?\s*{escaped_doi}\b", "", answer, flags=re.IGNORECASE)
    return re.sub(rf"\bPMID\s*[:：]?\s*{escaped_pmid}\b", "", answer, flags=re.IGNORECASE)


def _remove_model_external_links(answer: str) -> tuple[str, int]:
    """Strip model-authored web links; the UI renders verified DOI/PMID links."""
    removed = 0

    def replace_markdown(match: re.Match[str]) -> str:
        nonlocal removed
        removed += 1
        label = match.group(1).strip()
        return "" if label.casefold() in {"", "svg", "link", "source", "来源"} else label

    sanitized = MARKDOWN_LINK.sub(replace_markdown, answer)
    sanitized, raw_count = RAW_HTTP_URL.subn("", sanitized)
    return sanitized, removed + raw_count


def verify_and_sanitize(answer: str, outputs: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Verify citations and remove unsupported identifiers deterministically.

    The returned report intentionally contains counts and error classes only:
    raw question, answer, claim text and identifiers stay out of audit logs.
    """
    answer, removed_external_link_count = _remove_model_external_links(answer)
    records = source_records(outputs)
    available_dois = {doi for doi, _ in records if doi}
    available_pmids = {pmid for _, pmid in records if pmid}
    doi_to_pmids: dict[str, set[str]] = {}
    pmid_to_dois: dict[str, set[str]] = {}
    for doi, pmid in records:
        if doi and pmid:
            doi_to_pmids.setdefault(doi, set()).add(pmid)
            pmid_to_dois.setdefault(pmid, set()).add(doi)

    cited_dois = {_normal_doi(value) for value in DOI.findall(answer)}
    cited_pmids = {_normal_pmid(value) for value in PMID.findall(answer)}
    hallucinated_dois = sorted(doi for doi in cited_dois if doi and doi not in available_dois)
    hallucinated_pmids = sorted(pmid for pmid in cited_pmids if pmid and pmid not in available_pmids)

    mismatched: list[tuple[str, str]] = []
    # Pair identifiers only when they appear together in a short local citation
    # expression.  This avoids treating citations from neighbouring sentences as
    # a pair.
    for match in re.finditer(r"(?:DOI\s*[:：]?\s*)?(10\.\d{4,9}/[-._;()/:a-z0-9]+)[^\n]{0,80}?(?:PMID\s*[:：]?\s*)(\d{5,10})", answer, re.I):
        doi, pmid = _normal_doi(match.group(1)), _normal_pmid(match.group(2))
        if doi in available_dois and pmid in available_pmids and pmid not in doi_to_pmids.get(doi, set()):
            mismatched.append((doi, pmid))

    sanitized = answer
    for doi, pmid in mismatched:
        sanitized = _remove_pair(sanitized, doi, pmid)
    for doi in hallucinated_dois:
        sanitized = re.sub(rf"\bDOI\s*[:：]?\s*{re.escape(doi)}\b", "", sanitized, flags=re.IGNORECASE)
    for pmid in hallucinated_pmids:
        sanitized = re.sub(rf"\bPMID\s*[:：]?\s*{re.escape(pmid)}\b", "", sanitized, flags=re.IGNORECASE)
    sanitized = re.sub(r"[，,;；]\s*[，,;；]", "；", sanitized)

    verified = len(cited_dois - set(hallucinated_dois)) + len(cited_pmids - set(hallucinated_pmids))
    return sanitized, {
        "source_record_count": len(records),
        "verified_identifier_count": verified,
        "hallucinated_identifier_count": len(hallucinated_dois) + len(hallucinated_pmids),
        "mismatched_pair_count": len(mismatched),
        "removed_external_link_count": removed_external_link_count,
        "degraded": bool(hallucinated_dois or hallucinated_pmids or mismatched or removed_external_link_count),
    }
