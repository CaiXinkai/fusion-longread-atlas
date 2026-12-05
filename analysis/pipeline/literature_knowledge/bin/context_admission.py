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
# A disease may occur in the same sentence as a fusion while functioning only
# as a comparator, historical reference or method analogy. Such mentions do
# not establish a fusion--disease relation.
REFERENCE_CONTEXT = re.compile(
    r"\b(?:lesson\s+from|based\s+on|compared\s+with|comparison\s+(?:with|of)|"
    r"analog(?:y|ous)|review\s+of|model(?:led)?\s+(?:after|on))\b", re.I
)
AMBIGUOUS_SHORT_DISEASE_ALIASES = {"RMS", "ARMS", "LUAD"}


def _same_clause(sentence: str, left: int, right: int) -> bool:
    """Require two spans to remain within one independent clause."""
    start, end = sorted((left, right))
    # Keep gene fusion separators (``::``) inside a clause; a lone colon is a
    # discourse boundary that commonly introduces a comparison or example.
    return not bool(re.search(r"(?<!:):(?!:)|[;.!?]", sentence[start:end]))


def _reference_between(sentence: str, candidate: "Candidate", fusion_start: int, fusion_end: int) -> bool:
    start = min(candidate.start, fusion_start)
    end = max(candidate.end, fusion_end)
    return bool(REFERENCE_CONTEXT.search(sentence[start:end]))


def _direct_disease_relation(sentence: str, candidate: "Candidate", fusion_start: int, fusion_end: int) -> bool:
    """Accept only a local linguistic link between a disease and fusion span."""
    if not _same_clause(sentence, candidate.start, fusion_start):
        return False
    if candidate.start >= fusion_end:
        between = sentence[fusion_end:candidate.start]
        return bool(re.search(
            r"\b(?:in|among|within|of|for|from|positive\s+(?:in|for)?|"
            r"detected\s+in|identified\s+in|found\s+in|associated\s+with|"
            r"defines?|characteri[sz]es?|drives?)\b", between, re.I
        ))
    between = sentence[candidate.end:fusion_start]
    # In a coordination such as "ALK-positive lymphoma and lung cancer with
    # EML4-ALK", the postposed relation belongs to the final conjunct (lung
    # cancer), not to lymphoma.  Never propagate a fusion relation across a
    # coordinating boundary; this deliberately favors precision over recall.
    if re.search(r"\b(?:and|or)\b", between, re.I):
        return False
    return bool(re.search(
        r"\b(?:with|harbou?ring|carrying|containing|expressing|positive\s+for|"
        r"characteri[sz]ed\s+by|defined\s+by|driven\s+by|associated\s+with|"
        r"in\s+which|whose)\b", between, re.I
    ))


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
            if candidate.surface.upper() in AMBIGUOUS_SHORT_DISEASE_ALIASES:
                reason = "AMBIGUOUS_DISEASE_ABBREVIATION"
            elif _reference_between(sentence, candidate, fusion_start, fusion_end):
                reason = "REFERENCE_OR_COMPARISON_CONTEXT"
            elif any(
                (m.start() >= candidate.end and "complicated" in m.group(0).casefold())
                or (m.end() <= candidate.start and not "complicated" in m.group(0).casefold())
                for m in scoped
            ):
                reason = "COMORBID_OR_HISTORY_CONTEXT"
            elif MISDIAGNOSIS.search(window):
                reason = "MISDIAGNOSIS_OR_DIFFERENTIAL_CONTEXT"
            elif not _direct_disease_relation(sentence, candidate, fusion_start, fusion_end):
                reason = "NO_DIRECT_FUSION_DISEASE_RELATION"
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
