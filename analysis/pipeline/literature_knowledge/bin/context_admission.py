"""Offline, span-grounded admission of disease/pathway/drug context candidates.

This is deliberately a *gate*, not a generative extractor.  It only accepts
an exact, versioned ontology alias in the same evidence sentence as a fusion.
Everything rejected is returned with a machine-readable reason for audit.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


NEGATED = re.compile(r"\b(no|not|without|negative for|failed to detect|absence of)\b", re.I)
UNCERTAIN = re.compile(r"\b(may|might|could|possibly|suggests?|potential(?:ly)?|putative|candidate)\b", re.I)
COMORBID = re.compile(r"\b(complicated with|history of|previous(?:ly)? diagnosed|co-?existing|comorbid)\b", re.I)
# The word lymphoma in the expanded ALK name is a gene-name token, not a tumour context.
GENE_NAME_DISEASE = re.compile(
    r"\b(?:anaplastic lymphoma kinase|ALK\s*\(\s*anaplastic lymphoma kinase\s*\)|"
    r"Ewing sarcoma breakpoint region\s*1|Friend leukemia (?:virus )?integration\s*1)\b", re.I
)
MISDIAGNOSIS = re.compile(r"\b(?:misdiagnos(?:ed|is)|differential diagnos(?:is|es)|mimic(?:s|ked)?)\b", re.I)


@dataclass(frozen=True)
class Term:
    entity_type: str
    label: str
    ontology_id: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class Candidate:
    term: Term
    start: int
    end: int
    surface: str
    source: str = "ontology-rules"
    confidence: float = 1.0


def ontology_namespace(ontology_id: str) -> str:
    """Return an explicit namespace even for Reactome's dash-delimited IDs."""
    if ontology_id.startswith("R-HSA-"):
        return "Reactome"
    return ontology_id.split(":", 1)[0]


def load_terms(path: Path) -> list[Term]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle, delimiter="\t")
        required = {"entity_type", "label", "ontology_id", "aliases"}
        if not rows.fieldnames or not required.issubset(rows.fieldnames):
            raise ValueError(f"Context ontology {path} must contain {sorted(required)}")
        return [Term(r["entity_type"], r["label"], r["ontology_id"],
                     tuple(x.strip() for x in r["aliases"].split("|") if x.strip())) for r in rows]


def find_candidates(sentence: str, terms: Iterable[Term]) -> list[Candidate]:
    candidates: list[Candidate] = []
    occupied: set[tuple[str, int, int]] = set()
    for term in terms:
        for alias in term.aliases:
            for match in re.finditer(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", sentence, re.I):
                key = (term.entity_type, match.start(), match.end())
                if key not in occupied:
                    occupied.add(key)
                    candidates.append(Candidate(term, match.start(), match.end(), match.group(0)))
    return sorted(candidates, key=lambda c: (c.start, -(c.end - c.start), c.term.label))


def _candidate_window(sentence: str, candidate: Candidate, radius: int = 72) -> str:
    return sentence[max(0, candidate.start - radius):min(len(sentence), candidate.end + radius)]


def admit(sentence: str, fusion_start: int | None, fusion_end: int | None,
          candidates: Iterable[Candidate]) -> tuple[list[Candidate], list[dict]]:
    """Accept only asserted, fusion-linked ontology terms; retain all rejects."""
    accepted: list[Candidate] = []
    audit: list[dict] = []
    if fusion_start is None or fusion_end is None:
        return accepted, [{"decision": "REJECT", "reason_code": "NO_FUSION_SPAN", "sentence": sentence}]
    for candidate in candidates:
        window = _candidate_window(sentence, candidate)
        reason: str | None = None
        if candidate.term.entity_type == "disease" and any(
            start <= candidate.start and candidate.end <= end
            for start, end in ((m.start(), m.end()) for m in GENE_NAME_DISEASE.finditer(sentence))
        ):
            reason = "GENE_NAME_DISEASE_TOKEN"
        elif NEGATED.search(window):
            reason = "NEGATED_CONTEXT"
        elif UNCERTAIN.search(window):
            reason = "UNCERTAIN_CONTEXT"
        elif candidate.term.entity_type == "disease":
            # "lymphoma complicated with [fusion-positive] lung adenocarcinoma"
            # must reject lymphoma but retain the fusion-bearing lung tumour;
            # a history phrase before a disease is likewise not a fusion context.
            scoped = list(COMORBID.finditer(sentence))
            if any(
                (m.start() >= candidate.end and "complicated" in m.group(0).casefold())
                or (m.end() <= candidate.start and not "complicated" in m.group(0).casefold())
                for m in scoped
            ):
                reason = "COMORBID_OR_HISTORY_CONTEXT"
            elif MISDIAGNOSIS.search(window):
                reason = "MISDIAGNOSIS_OR_DIFFERENTIAL_CONTEXT"
        elif candidate.term.entity_type == "drug" and not re.search(r"\b(inhibit(?:ed|or|ion)?|target(?:ed|ing)?|treat(?:ed|ment)?|response|sensitive|resistan)\b", window, re.I):
            reason = "NO_THERAPEUTIC_RELATION"
        if reason:
            audit.append({"decision": "REJECT", "reason_code": reason, "entity_type": candidate.term.entity_type,
                          "label": candidate.term.label, "ontology_id": candidate.term.ontology_id,
                          "start": candidate.start, "end": candidate.end, "surface": candidate.surface,
                          "sentence": sentence})
        else:
            accepted.append(candidate)
            audit.append({"decision": "ACCEPT", "reason_code": "SAME_SENTENCE_FUSION_GROUNDED",
                          "entity_type": candidate.term.entity_type, "label": candidate.term.label,
                          "ontology_id": candidate.term.ontology_id, "start": candidate.start, "end": candidate.end,
                          "surface": candidate.surface, "sentence": sentence})
    return accepted, audit
