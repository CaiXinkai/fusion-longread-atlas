"""Read-only hybrid full-text/vector retrieval with bounded graph expansion."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class RAGConfigurationError(RuntimeError):
    pass


# These patterns provide a bounded display fallback for historic rule-derived
# claims that predate typed cancer/pathway/drug fields.  They only surface a
# term literally present in source-grounded text; they do not infer a causal
# relation or a treatment recommendation.
_CANCER_CONTEXT_PATTERN = re.compile(
    r"\b(?:(?:non[- ]small[- ]cell|small[- ]cell|metastatic|pediatric)\s+)?"
    r"(?:lung|breast|colorectal|colon|rectal|ovarian|prostate|gastric|liver|"
    r"pancreatic|thyroid|renal|kidney|bladder|cervical|endometrial|uterine|vulvar|testicular|"
    r"esophageal|oral|nasopharyngeal|oropharyngeal|laryngeal|thymic|melanoma|mesothelioma|"
    r"glioblastoma|glioma|medulloblastoma|retinoblastoma|"
    r"chronic\s+myelo(?:genous)?\s+leukemia|cml|leukemia|lymphoma|rhabdomyosarcoma|"
    r"osteosarcoma|liposarcoma|leiomyosarcoma|angiosarcoma|fibrosarcoma|"
    r"(?:extra[- ]?(?:skeletal|osseous)\s+)?ewing(?:['’]s)?\s+(?:sarcoma|family(?:\s+(?:of\s+)?tumou?rs?)?|tumou?r)|esft|sarcoma|"
    r"myeloma|neuroblastoma|hepatocellular carcinoma|head and neck|biliary|cholangiocarcinoma|"
    r"small intestinal|schwannomas?)"
    r"(?:\s+(?:cancer|carcinoma|adenocarcinoma|sarcoma|leukemia|lymphoma))?\b",
    re.IGNORECASE,
)
# Chinese full text is retained for a subset of source papers.  `\b` is not
# dependable between adjacent Han characters, so Ewing-family terms use their
# own literal matcher rather than being forced through the English token rule.
_EWING_SARCOMA_CHINESE_PATTERN = re.compile(r"(?:尤因|尤文)(?:氏)?肉瘤(?:家族(?:肿瘤)?)?")
# Keep a documented tumour entity at an unusual site distinct from the broad
# organ-cancer label.  A cervical PNET is not a cervical carcinoma.
_SITE_SPECIFIC_TUMOUR_PATTERN = re.compile(
    r"\b(?:cervical|cervix)\s+(?:primitive\s+neuroectodermal\s+tumou?r|pnet)\b",
    re.IGNORECASE,
)
_ANATOMICAL_SITE_ONLY_TERMS = {
    "lung", "renal", "kidney", "liver", "cervical", "endometrial", "uterine",
    "vulvar", "testicular", "thyroid", "pancreatic", "oral", "nasopharyngeal",
    "oropharyngeal", "laryngeal", "thymic", "biliary", "colon", "breast", "prostate",
}
_PATHWAY_CONTEXT_PATTERN = re.compile(
    r"\b(?:[A-Za-z0-9β/+\-]+\s+){0,5}(?:pathway|signaling|cascade)\b", re.IGNORECASE
)
_THERAPEUTIC_TERMS = (
    "crizotinib", "alectinib", "ceritinib", "brigatinib", "lorlatinib",
    "entrectinib", "repotrectinib", "gilteritinib", "imatinib", "dasatinib",
    "nilotinib", "osimertinib", "gefitinib", "erlotinib", "pembrolizumab",
    "nivolumab", "chemotherapy", "radiotherapy",
)
# Curated molecular-target reference used only to label a drug as
# *fusion-directed*.  A drug mention alone remains a treatment context, not
# evidence that it targets the fusion.  The set deliberately includes only
# stable, gene-level targets used by this catalogue; unsupported/unknown drugs
# are withheld from the directed-therapy facet rather than guessed.
_DRUG_TARGETS = {
    "crizotinib": {"ALK", "MET", "ROS1"},
    "alectinib": {"ALK"},
    "ceritinib": {"ALK"},
    "brigatinib": {"ALK"},
    "lorlatinib": {"ALK", "ROS1"},
    "entrectinib": {"NTRK1", "NTRK2", "NTRK3", "ROS1"},
    "repotrectinib": {"NTRK1", "NTRK2", "NTRK3", "ROS1"},
    "gilteritinib": {"FLT3"},
    "imatinib": {"ABL1", "KIT", "PDGFRA", "PDGFRB"},
    "dasatinib": {"ABL1", "SRC", "KIT", "PDGFRA", "PDGFRB"},
    "nilotinib": {"ABL1", "KIT", "PDGFRA", "PDGFRB"},
    "osimertinib": {"EGFR"},
    "gefitinib": {"EGFR"},
    "erlotinib": {"EGFR"},
}
_DIRECT_DRUG_PREDICATES = {"ASSOCIATED_WITH_DRUG_RESPONSE", "THERAPEUTIC_RELEVANCE_CANDIDATE"}
_OTHER_TREATMENT_TERMS = {"chemotherapy", "radiotherapy", "pembrolizumab", "nivolumab"}
_THERAPY_RELATION_PATTERN = re.compile(
    r"\b(?:treated\s+with|treatment\s+with|respond(?:ed|s|ing)?\s+to|"
    r"sensitive\s+to|resistan(?:t|ce)\s+to|inhibitor|therap(?:y|ies)|"
    r"administered|received|combined\s+with)\b",
    re.IGNORECASE,
)
# Stable historical symbols used by source literature.  These aliases are
# only considered as a direction-preserving *pair* by `_fusion_spans`; e.g.
# `EWS/FLI-1` can match EWSR1|FLI1, but a standalone `EWS` cannot create a
# fusion context.
_FUSION_PARTNER_TITLE_ALIASES = {
    "ABL1": ("ABL",),
    "EWSR1": ("EWS",),
    "FLI1": ("FLI-1",),
}
# Historic literature imports contain one audited entity-level typo: every
# claim attached to EWSR1|FLII names the EWS--FLI-1 fusion.  FLII is itself a
# valid gene symbol, so this must remain a full-pair correction rather than a
# global partner-symbol rewrite.
_LITERATURE_FUSION_PAIR_ALIASES = {
    "EWSR1|FLII": "EWSR1|FLI1",
}
_POSITIVE_CANCER_PREDICATES = {"DETECTED_IN", "ASSOCIATED_WITH_CLINICAL_CONTEXT"}

# Catalogue labels are derived from source-grounded claims, but their literal
# surface forms are too inconsistent to act as reliable facets.  These rules
# intentionally recognize only bounded disease/pathway names; they do not
# classify arbitrary prose as a cancer or a pathway.
_PATHWAY_TERMS = (
    ("RAS/MAPK signaling pathway", re.compile(r"\b(?:MAPK|RAS(?:\s*/\s*MAPK)?|ERK)\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
    ("JAK-STAT signaling pathway", re.compile(r"\bJAK\d*[- /]?STAT\d*\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
    ("Wnt/β-catenin pathway", re.compile(r"\bWnt\s*(?:/|[- ])\s*(?:β|beta)[- ]?catenin\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
    ("ALK signaling pathway", re.compile(r"\bALK\s*(?:signaling(?:\s+pathway)?|pathway)\b", re.IGNORECASE)),
    ("MET signaling pathway", re.compile(r"\b(?:(?:HGF|hepatocyte\s+growth\s+factor)\s*/\s*)?MET\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
    ("PI3K/AKT signaling pathway", re.compile(r"\bPI3K(?:\s*/\s*AKT)?\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
    ("EGFR signaling pathway", re.compile(r"\b(?:AREG[- ]?)?EGFR\s*(?:signaling\s*)?pathway\b", re.IGNORECASE)),
)
_ACTIVATION_PATTERN = re.compile(r"\b(?:activate|activates|activated|activation|drive|drives|driven|induce|induces|induced)\b", re.IGNORECASE)
_INHIBITION_PATTERN = re.compile(r"\b(?:inhibit|inhibits|inhibited|inhibition|block|blocks|blocked|suppress|suppresses|suppressed)\b", re.IGNORECASE)
_GENERIC_NAMED_PATHWAY_PATTERN = re.compile(
    r"\b([A-Za-z0-9β]+(?:[-/][A-Za-z0-9β]+){1,5})\s+(?:signaling\s+)?pathway\b",
    re.IGNORECASE,
)
_GENERIC_PATHWAY_NOISE = {"pathway", "signaling", "downstream", "upstream", "important", "canonical"}
_NEGATED_CANCER_CONTEXT_PATTERN = re.compile(
    r"\b(?:not\s+(?:found|detected|present|identified|observed|seen)|"
    r"no|none|without|absence\s+of|negative\s+for)\b.{0,120}$",
    re.IGNORECASE,
)
_NEGATED_FUSION_PATTERN = re.compile(
    r"\b(?:fusion(?:\s+(?:gene|transcript))?|transcript|gene\s+rearrangement)\b"
    r".{0,100}\b(?:not\s+(?:detected|found|identified|present)|negative\s+for)\b",
    re.IGNORECASE,
)
_GENE_NAME_DISEASE_SPANS = (
    # "lymphoma" in the expanded name of ALK is part of a gene name, not an
    # EML4--ALK disease context.  Accept the common parenthesized/positive
    # forms so a sentence such as "Anaplastic Lymphoma Kinase (ALK)-positive
    # NSCLC" cannot leak a lymphoma label into the fusion profile.
    re.compile(r"\banaplastic\s+lymphoma\s+(?:receptor\s+)?(?:tyrosine\s+)?kinase(?:\s*\([^)]*\))?(?:[-\s]*positive)?\b", re.IGNORECASE),
)
_PATHWAY_ACTIVATION_PATTERN = re.compile(
    r"\b(?:activate|activates|activated|activation|drive|drives|driven|induce|induces|induced|promote|promotes|promoted)\b",
    re.IGNORECASE,
)
_PATHWAY_INHIBITION_PATTERN = re.compile(
    r"\b(?:inhibit|inhibits|inhibited|inhibition|block|blocks|blocked|suppress|suppresses|suppressed)\b",
    re.IGNORECASE,
)
_CHINESE_FILTER_ALIASES = {
    "肺癌": "lung cancer", "非小细胞肺癌": "non-small cell lung cancer", "肺腺癌": "lung adenocarcinoma",
    "神经鞘瘤": "schwannoma", "淋巴瘤": "lymphoma", "白血病": "leukemia", "肉瘤": "sarcoma",
    "乳腺癌": "breast cancer", "肝癌": "liver cancer", "胰腺癌": "pancreatic carcinoma",
    "结直肠癌": "colorectal cancer", "甲状腺癌": "thyroid cancer", "尤因肉瘤": "Ewing sarcoma",
    "尤文肉瘤": "Ewing sarcoma", "激活": "activated", "抑制": "inhibited",
}


@dataclass(frozen=True)
class RetrievedPassage:
    passage_id: str
    score: float
    retrieval_modes: tuple[str, ...]
    article_id: str
    title: str
    doi: str | None
    pmid: str | None
    section_name: str
    text: str
    entities: list[dict[str, Any]]
    claims: list[dict[str, Any]]


class OllamaEmbedder:
    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
        if not self.base_url.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise RAGConfigurationError("Embedding endpoint must be loopback-only")
        self.model = model or os.getenv("RAG_EMBEDDING_MODEL", "bge-m3")
        self.timeout = timeout or float(os.getenv("RAG_EMBEDDING_TIMEOUT", "120"))
        self.retries = max(1, int(os.getenv("RAG_EMBEDDING_RETRIES", "3")))
        self.retry_backoff = max(0.0, float(os.getenv("RAG_EMBEDDING_RETRY_BACKOFF", "5")))

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = json.dumps({"model": self.model, "input": texts}, ensure_ascii=False).encode("utf-8")
        request = Request(f"{self.base_url}/api/embed", data=payload,
                          headers={"Content-Type": "application/json"}, method="POST")
        result: dict[str, Any] | None = None
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    result = json.load(response)
                break
            except (HTTPError, URLError, TimeoutError) as exc:
                last_error = exc
                retryable = not isinstance(exc, HTTPError) or exc.code == 429 or exc.code >= 500
                if attempt >= self.retries or not retryable:
                    raise RAGConfigurationError(
                        f"Embedding service unavailable after {attempt} attempt(s): {type(exc).__name__}"
                    ) from exc
                time.sleep(self.retry_backoff * attempt)
        if result is None:
            raise RAGConfigurationError("Embedding service returned no response") from last_error
        vectors = result.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise RAGConfigurationError("Embedding service returned an invalid response")
        return vectors


class Neo4jRAGRetriever:
    """Retrieve passages without exposing Cypher or database credentials to Skills."""

    def __init__(self, uri: str, username: str, password: str, database: str = "neo4j",
                 embedder: OllamaEmbedder | None = None):
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise RAGConfigurationError("Install the neo4j Python driver to enable RAG") from exc
        if not uri.startswith(("bolt://127.0.0.1:", "bolt://localhost:", "neo4j://127.0.0.1:", "neo4j://localhost:")):
            raise RAGConfigurationError("Neo4j URI must be loopback-only")
        self.driver = GraphDatabase.driver(uri, auth=(username, password))
        self.database = database
        self.embedder = embedder or OllamaEmbedder()

    @classmethod
    def from_environment(cls) -> "Neo4jRAGRetriever":
        password = os.getenv("NEO4J_PASSWORD", "")
        if not password:
            raise RAGConfigurationError("NEO4J_PASSWORD is required")
        return cls(os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"),
                   os.getenv("NEO4J_USERNAME", "neo4j"), password,
                   os.getenv("NEO4J_DATABASE", "neo4j"))

    def close(self) -> None:
        self.driver.close()

    def status(self) -> dict[str, Any]:
        self.driver.verify_connectivity()
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            indexes = {record["name"]: record["state"] for record in session.run(
                "SHOW INDEXES YIELD name,state WHERE name IN ['passage_embedding','passage_fulltext'] RETURN name,state"
            )}
        return {"ready": all(indexes.get(name) == "ONLINE" for name in ("passage_embedding", "passage_fulltext")),
                "indexes": indexes, "embedding_model": self.embedder.model}

    @staticmethod
    def _rrf(rows: list[dict[str, Any]], mode: str, scores: dict[str, dict[str, Any]], k: int = 60) -> None:
        for rank, row in enumerate(rows, 1):
            passage_id = str(row["passage_id"])
            item = scores.setdefault(passage_id, {"rrf": 0.0, "modes": set()})
            item["rrf"] += 1.0 / (k + rank)
            item["modes"].add(mode)

    def search(self, query: str, gene_pair_id: str | None = None, top_k: int = 10) -> dict[str, Any]:
        query = query.strip()
        fulltext_terms = re.sub(r'[+\-!(){}\[\]^"~*?:\\/]|&&|\|\|', ' ', query)
        fulltext_terms = " ".join(fulltext_terms.split()) or query
        top_k = max(1, min(int(top_k), 20))
        candidate_limit = min(top_k * 5, 100)
        index_limit = min(max(candidate_limit * 20, 200), 2000) if gene_pair_id else candidate_limit
        vector = self.embedder.embed([query])[0]
        filters = {"gene_pair_id": gene_pair_id or "", "limit": candidate_limit,
                   "index_limit": index_limit}
        vector_query = """
        CALL db.index.vector.queryNodes('passage_embedding', $index_limit, $embedding)
        YIELD node, score
        WHERE $gene_pair_id = '' OR EXISTS {
          MATCH (node)<-[:HAS_PASSAGE]-(:Article)-[:MENTIONS]->(e:Entity)
          WHERE replace(e.normalized_id, '--', '|') = $gene_pair_id
             OR replace(e.label, '--', '|') = $gene_pair_id
             OR EXISTS {
               MATCH (e)-[:MAPS_TO_ATLAS]->(g:GenePair)
               WHERE g.gene_pair_id = $gene_pair_id
             }
        }
        RETURN node.passage_id AS passage_id, score ORDER BY score DESC LIMIT $limit
        """
        fulltext_query = """
        CALL db.index.fulltext.queryNodes('passage_fulltext', $search_text, {limit: $index_limit})
        YIELD node, score
        WHERE $gene_pair_id = '' OR EXISTS {
          MATCH (node)<-[:HAS_PASSAGE]-(:Article)-[:MENTIONS]->(e:Entity)
          WHERE replace(e.normalized_id, '--', '|') = $gene_pair_id
             OR replace(e.label, '--', '|') = $gene_pair_id
             OR EXISTS {
               MATCH (e)-[:MAPS_TO_ATLAS]->(g:GenePair)
               WHERE g.gene_pair_id = $gene_pair_id
             }
        }
        RETURN node.passage_id AS passage_id, score ORDER BY score DESC LIMIT $limit
        """
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            vector_rows = [record.data() for record in session.run(
                vector_query, embedding=vector, **filters)]
            text_rows = [record.data() for record in session.run(
                fulltext_query, search_text=fulltext_terms, **filters)]
            scores: dict[str, dict[str, Any]] = {}
            self._rrf(vector_rows, "vector", scores); self._rrf(text_rows, "fulltext", scores)
            ordered = sorted(scores, key=lambda key: (-scores[key]["rrf"], key))[:top_k]
            if not ordered:
                return {"query": query, "gene_pair_id": gene_pair_id, "passages": [], "scope": {"top_k": top_k}}
            detail_query = """
            UNWIND $ids AS passage_id
            MATCH (a:Article)-[:HAS_PASSAGE]->(p:Passage {passage_id: passage_id})
            CALL {
              WITH a OPTIONAL MATCH (a)-[:MENTIONS]->(e:Entity)
              RETURN collect(DISTINCT {entity_id:e.entity_id,label:e.label,entity_type:e.entity_type,normalized_id:e.normalized_id})[0..25] AS entities
            }
            CALL {
              WITH p OPTIONAL MATCH (c:Claim)-[:SUPPORTED_BY]->(p)
              RETURN collect(DISTINCT {claim_id:c.claim_id,predicate:c.predicate,evidence_type:c.evidence_type,polarity:c.polarity,
                assertion_status:c.assertion_status,graph_layer:c.graph_layer,validation_codes:c.validation_codes,
                evidence_state:c.evidence_state,extractor_name:c.extractor_name,subject_id:c.subject_id,
                object_id:c.object_id,object_text:c.object_text,review_status:c.review_status,
                evidence_sentence:c.evidence_sentence})[0..25] AS claims
            }
            CALL {
              WITH a OPTIONAL MATCH (a)-[:MENTIONS]->(:Entity)-[:MAPS_TO_ATLAS]->(g:GenePair)
              OPTIONAL MATCH (s:Sample)-[:OBSERVED_GENE_PAIR]->(g)
              WITH g,count(DISTINCT s) AS sample_count
              RETURN collect(DISTINCT {gene_pair_id:g.gene_pair_id,fusion_name:g.fusion_name,sample_count:sample_count})[0..10] AS atlas_context
            }
            RETURN p.passage_id AS passage_id,a.article_id AS article_id,a.title AS title,a.doi AS doi,a.pmid AS pmid,
              p.section_name AS section_name,p.text AS text,entities,claims,atlas_context
            """
            details = {record["passage_id"]: record.data() for record in session.run(detail_query, ids=ordered)}
        passages = []
        for passage_id in ordered:
            if passage_id not in details:
                continue
            item = details[passage_id]
            item["score"] = round(scores[passage_id]["rrf"], 8)
            item["retrieval_modes"] = sorted(scores[passage_id]["modes"])
            passages.append(item)
        return {"query": query, "gene_pair_id": gene_pair_id, "passages": passages,
                "scope": {"top_k": top_k, "candidate_limit_per_retriever": candidate_limit,
                          "index_scan_limit_per_retriever": index_limit,
                          "fusion_method": "reciprocal_rank_fusion", "graph_expansion": "article_entities_and_claims"}}

    @staticmethod
    def _literature_fusion_id(value: str) -> str:
        """Normalize an exported fusion identifier without changing its direction."""
        normalized = str(value or "").strip().upper().replace("--", "|").replace("::", "|")
        return _LITERATURE_FUSION_PAIR_ALIASES.get(normalized, normalized)

    @staticmethod
    def _literature_fusion_source_ids(canonical_id: str) -> list[str]:
        """Return the exact stored IDs that belong to an audited canonical pair."""
        return [
            canonical_id,
            *(source_id for source_id, target_id in _LITERATURE_FUSION_PAIR_ALIASES.items()
              if target_id == canonical_id),
        ]

    @staticmethod
    def _distinct_text(values: list[Any], limit: int = 12) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            text = re.sub(r"\s+", " ", str(value or "")).strip()
            if not text or text.casefold() in seen:
                continue
            seen.add(text.casefold())
            result.append(text)
            if len(result) >= limit:
                break
        return result

    @staticmethod
    def _fusion_specific_titles(values: list[Any], fusion_id: str) -> list[str]:
        """Keep a title only when it explicitly names both fusion partners."""
        partners = [part.strip() for part in str(fusion_id or "").split("|") if part.strip()]
        if len(partners) != 2:
            return []
        patterns = []
        for partner in partners:
            aliases = (partner, *_FUSION_PARTNER_TITLE_ALIASES.get(partner.upper(), ()))
            alternatives = "|".join(re.escape(item) for item in aliases)
            patterns.append(re.compile(
                rf"(?<![A-Za-z0-9])(?:{alternatives})(?![A-Za-z0-9])",
                re.IGNORECASE,
            ))
        return [str(value) for value in values if value and all(pattern.search(str(value)) for pattern in patterns)]

    @staticmethod
    def _pathway_direction(sentence: str, start: int, end: int) -> str:
        """Assign direction only when the verb is locally tied to the pathway.

        This excludes statements such as "an ALK inhibitor blocked downstream
        signalling", which describe a treatment action rather than the
        direction of signalling driven by the fusion itself.
        """
        before = sentence[max(0, start - 35):start]
        after = sentence[end:min(len(sentence), end + 35)]
        def direct(pattern: re.Pattern[str]) -> bool:
            return bool(
                re.search(rf"{pattern.pattern}(?:\s+(?:the|this|a|an|its))?\s*$", before, pattern.flags)
                or re.search(rf"{pattern.pattern}\s+of\s+(?:the\s+)?$", before, pattern.flags)
                or re.match(rf"^\s*(?:(?:is|was|were|has been)\s+)?{pattern.pattern}", after, pattern.flags)
            )

        if direct(_PATHWAY_ACTIVATION_PATTERN):
            return "activated"
        if direct(_PATHWAY_INHIBITION_PATTERN):
            lower = sentence.casefold()
            if "inhibitor" in lower or any(term in lower for term in _THERAPEUTIC_TERMS):
                return "regulation direction unclear"
            return "inhibited"
        return "regulation direction unclear"

    @classmethod
    def _source_text_contexts(cls, texts: list[Any]) -> dict[str, list[str]]:
        """Extract bounded, literal context labels from cited source text.

        This is only a compatibility layer for older untyped claims.  New
        neural-symbolic claims keep their typed fields and take precedence.
        """
        cancers: list[str] = []
        for value in texts:
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(value or "")):
                cancers.extend(label for _, label in cls._cancer_context_matches(sentence))
        pathways = cls._canonical_pathways(texts)
        joined = "\n".join(str(text or "") for text in texts)
        lower = joined.casefold()
        drugs = [term for term in _THERAPEUTIC_TERMS if re.search(rf"\b{re.escape(term)}\b", lower)]
        return {
            "cancers": cls._canonical_cancers(cancers),
            "pathways": pathways,
            "drugs": cls._distinct_text(drugs),
        }

    @staticmethod
    def _sentence_mentions_fusion(sentence: str, fusion_id: str) -> bool:
        return bool(Neo4jRAGRetriever._fusion_spans(sentence, fusion_id))

    @staticmethod
    def _fusion_spans(sentence: str, fusion_id: str) -> list[tuple[int, int]]:
        """Find explicit, direction-preserving written forms of one fusion."""
        partners = [part.strip() for part in str(fusion_id or "").split("|") if part.strip()]
        if len(partners) != 2:
            return []
        left = (partners[0], *_FUSION_PARTNER_TITLE_ALIASES.get(partners[0].upper(), ()))
        right = (partners[1], *_FUSION_PARTNER_TITLE_ALIASES.get(partners[1].upper(), ()))
        pattern = re.compile(
            rf"(?<![A-Za-z0-9])(?:{'|'.join(re.escape(value) for value in left)})"
            rf"\s*(?:--|::|:|[-/])\s*"
            rf"(?:{'|'.join(re.escape(value) for value in right)})(?![A-Za-z0-9])",
            re.IGNORECASE,
        )
        return [(match.start(), match.end()) for match in pattern.finditer(sentence)]

    @staticmethod
    def _cancer_context_matches(sentence: str) -> list[tuple[tuple[int, int], str]]:
        """Return literal non-negated cancer mentions outside expanded gene names."""
        matches: list[tuple[tuple[int, int], str]] = []
        source_matches = [
            *_CANCER_CONTEXT_PATTERN.finditer(sentence),
            *_EWING_SARCOMA_CHINESE_PATTERN.finditer(sentence),
            *_SITE_SPECIFIC_TUMOUR_PATTERN.finditer(sentence),
        ]
        for match in source_matches:
            if match.group(0).casefold().strip() in _ANATOMICAL_SITE_ONLY_TERMS:
                # A lesion site, metastasis site, or surgical target is not a
                # cancer entity.  This prevents "lung lesion" from becoming
                # "lung cancer" and avoids similar organ-site false labels.
                continue
            prefix = sentence[max(0, match.start() - 140):match.start()]
            if _NEGATED_CANCER_CONTEXT_PATTERN.search(prefix):
                continue
            if any(gene_span.start() <= match.start() and match.end() <= gene_span.end()
                   for gene_name_pattern in _GENE_NAME_DISEASE_SPANS
                   for gene_span in gene_name_pattern.finditer(sentence)):
                continue
            labels = Neo4jRAGRetriever._canonical_cancers([match.group(0)])
            matches.extend(((match.start(), match.end()), label) for label in labels)
        return matches

    @classmethod
    def _positive_cancer_contexts(cls, records: list[dict[str, Any]], fusion_id: str) -> list[str]:
        """Return cancer labels only from direct, affirmative fusion evidence.

        A paper-level co-mention or an ALK gene-name expansion is not enough to
        establish a cancer context for a fusion entity.
        """
        # A targeted backfill/new extractor attaches these fields only after
        # ontology mapping and assertion/scope gates.  When such records exist,
        # they supersede legacy free-text reconstruction for this fusion.  This
        # prevents an old, noisier Claim from reintroducing a rejected cancer.
        typed = [
            record for record in records
            if str(record.get("object_type") or "").casefold() == "disease"
            and record.get("object_id") and record.get("gating_codes")
            and str(record.get("polarity") or "").upper() not in {"NEGATED", "NEGATIVE"}
        ]
        if typed:
            return cls._distinct_text([
                str(record.get("cancer_type") or record.get("object_text") or "").strip()
                for record in typed
                if str(record.get("cancer_type") or record.get("object_text") or "").strip()
            ])
        labels: list[str] = []
        for record in records:
            if str(record.get("predicate") or "") not in _POSITIVE_CANCER_PREDICATES:
                continue
            if str(record.get("polarity") or "").upper() in {"NEGATED", "NEGATIVE"}:
                continue
            text = record.get("evidence_sentence") or record.get("evidence_paragraph") or ""
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text)):
                if not cls._fusion_spans(sentence, fusion_id):
                    continue
                if _NEGATED_FUSION_PATTERN.search(sentence):
                    continue
                fusion_spans = cls._fusion_spans(sentence, fusion_id)
                candidates = cls._cancer_context_matches(sentence)
                if not candidates:
                    continue
                distances = [
                    (min(max(0, start - cancer_end, cancer_start - end)
                         for start, end in fusion_spans), label)
                    for (cancer_start, cancer_end), label in candidates
                ]
                nearest = min(distance for distance, _ in distances)
                # A co-morbid prior malignancy may occur in the same sentence
                # as the fusion-positive tumour.  Retain only cancer mentions
                # locally anchored to the explicit fusion notation.  The
                # tolerance preserves enumerations such as "lung and colon
                # cancer with EML4--ALK" while rejecting remote history.
                tolerance = nearest + max(24, nearest // 2)
                labels.extend(label for distance, label in distances if distance <= tolerance)
        return cls._distinct_text(labels)

    @classmethod
    def _therapy_contexts(
        cls, records: list[dict[str, Any]], fusion_id: str
    ) -> tuple[list[str], list[str]]:
        """Separate fusion-directed drugs from non-specific treatment context.

        A drug is *directed* only when its curated molecular target overlaps a
        fusion partner and the cited Claim explicitly mentions that fusion in a
        therapeutic relation.  Chemotherapy, radiotherapy and checkpoint
        inhibitors may remain as separately labelled reported contexts, but
        never enter the fusion-directed drug facet.
        """
        partners = {
            partner.upper()
            for part in str(fusion_id or "").split("|")
            for partner in (part.strip(), *_FUSION_PARTNER_TITLE_ALIASES.get(part.strip().upper(), ()))
            if partner.strip()
        }
        directed: list[str] = []
        other_contexts: list[str] = []
        for record in records:
            predicate = str(record.get("predicate") or "")
            sentence = str(record.get("evidence_sentence") or "")
            paragraph = str(record.get("evidence_paragraph") or "")
            text = "\n".join(value for value in (sentence, paragraph) if value)
            if not text or not cls._fusion_spans(text, fusion_id):
                continue
            object_text = str(record.get("object_text") or "").casefold()
            lower = text.casefold()
            therapeutic_relation = bool(_THERAPY_RELATION_PATTERN.search(text))
            if predicate not in _DIRECT_DRUG_PREDICATES and not therapeutic_relation:
                continue
            for drug, targets in _DRUG_TARGETS.items():
                if drug in object_text or re.search(rf"\b{re.escape(drug)}\b", lower):
                    if partners.intersection(targets):
                        directed.append(drug)
            for treatment in _OTHER_TREATMENT_TERMS:
                if treatment in object_text or re.search(rf"\b{re.escape(treatment)}\b", lower):
                    other_contexts.append(treatment)
        return cls._distinct_text(directed), cls._distinct_text(other_contexts)

    @classmethod
    def _canonical_cancers(cls, values: list[Any]) -> list[str]:
        labels: list[str] = []
        for value in values:
            text = re.sub(r"\s+", " ", str(value or "")).strip()
            if not text:
                continue
            if _EWING_SARCOMA_CHINESE_PATTERN.search(text):
                labels.append("Ewing sarcoma")
                continue
            if _SITE_SPECIFIC_TUMOUR_PATTERN.search(text):
                labels.append("cervical PNET")
                continue
            candidates = _CANCER_CONTEXT_PATTERN.findall(text) or [text]
            for candidate in candidates:
                lower = candidate.casefold().strip()
                if re.search(r"\bschwannomas?\b", lower): label = "schwannoma"
                elif "non-small" in lower and "lung" in lower: label = "non-small cell lung cancer"
                elif "lung adenocarcinoma" in lower: label = "lung adenocarcinoma"
                elif re.search(r"\blung\b", lower): label = "lung cancer"
                elif "small intestinal" in lower: label = "small intestinal adenocarcinoma"
                elif "colorectal" in lower: label = "colorectal cancer"
                elif re.search(r"\bcolon\b", lower): label = "colon cancer"
                elif re.search(r"\bbreast\b", lower): label = "breast cancer"
                elif re.search(r"\bprostate\b", lower): label = "prostate cancer"
                elif re.search(r"\bthyroid\b", lower): label = "thyroid cancer"
                elif re.search(r"\brenal\b|\bkidney\b", lower): label = "renal cancer"
                elif re.search(r"\bliver\b", lower): label = "liver cancer"
                elif re.search(r"\bpancreatic\b", lower): label = "pancreatic carcinoma"
                elif re.search(r"\bhepatocellular carcinoma\b", lower): label = "hepatocellular carcinoma"
                elif re.search(r"\bbiliary\b", lower): label = "biliary tract cancer"
                elif re.search(r"\bcholangiocarcinoma\b", lower): label = "cholangiocarcinoma"
                elif re.search(r"\bhead and neck\b", lower): label = "head and neck cancer"
                elif re.search(r"\besophageal\b", lower): label = "esophageal cancer"
                elif re.search(r"\boral\b", lower): label = "oral cancer"
                elif re.search(r"\bnaso(?:pharyngeal|pharynx)\b", lower): label = "nasopharyngeal cancer"
                elif re.search(r"\boropharyngeal\b", lower): label = "oropharyngeal cancer"
                elif re.search(r"\blaryngeal\b", lower): label = "laryngeal cancer"
                elif re.search(r"\b(?:endometrial|uterine)\b", lower): label = "endometrial cancer"
                elif re.search(r"\bcervical\s+(?:primitive\s+neuroectodermal\s+tumou?r|pnet)\b", lower): label = "cervical PNET"
                elif re.search(r"\bcervical\b", lower): label = "cervical cancer"
                elif re.search(r"\bvulvar\b", lower): label = "vulvar cancer"
                elif re.search(r"\btesticular\b", lower): label = "testicular cancer"
                elif re.search(r"\bthymic\b", lower): label = "thymic cancer"
                elif re.search(r"\bmesothelioma\b", lower): label = "mesothelioma"
                elif re.search(r"\brhabdomyosarcoma\b", lower): label = "rhabdomyosarcoma"
                elif re.search(r"\bosteosarcoma\b", lower): label = "osteosarcoma"
                elif re.search(r"\bliposarcoma\b", lower): label = "liposarcoma"
                elif re.search(r"\bleiomyosarcoma\b", lower): label = "leiomyosarcoma"
                elif re.search(r"\bangiosarcoma\b", lower): label = "angiosarcoma"
                elif re.search(r"\bfibrosarcoma\b", lower): label = "fibrosarcoma"
                elif re.search(
                    r"\b(?:extra[- ]?(?:skeletal|osseous)\s+)?ewing(?:['’]s)?\s+"
                    r"(?:sarcoma|family(?:\s+(?:of\s+)?tumou?rs?)?|tumou?r)|esft\b",
                    lower,
                ): label = "Ewing sarcoma"
                elif re.search(r"\bmedulloblastoma\b", lower): label = "medulloblastoma"
                elif re.search(r"\bretinoblastoma\b", lower): label = "retinoblastoma"
                elif re.search(r"\b(?:chronic\s+myelo(?:genous)?\s+leukemia|cml)\b", lower): label = "chronic myeloid leukemia"
                elif re.search(r"\b(leukemia|lymphoma|sarcoma|melanoma|myeloma|neuroblastoma|glioma|glioblastoma)\b", lower): label = re.search(r"\b(leukemia|lymphoma|sarcoma|melanoma|myeloma|neuroblastoma|glioma|glioblastoma)\b", lower).group(1)
                elif len(text) <= 80: label = text
                else: continue
                labels.append(label)
        return cls._distinct_text(labels)

    @classmethod
    def _canonical_pathways(cls, values: list[Any]) -> list[str]:
        directions: dict[str, set[str]] = {}
        for value in values:
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(value or "")):
                known_spans: list[tuple[int, int]] = []
                for name, pattern in _PATHWAY_TERMS:
                    matches = list(pattern.finditer(sentence))
                    if not matches:
                        continue
                    known_spans.extend((match.start(), match.end()) for match in matches)
                    for match in matches:
                        directions.setdefault(name, set()).add(
                            cls._pathway_direction(sentence, match.start(), match.end())
                        )
                for match in _GENERIC_NAMED_PATHWAY_PATTERN.finditer(sentence):
                    # A controlled canonical label already covers this exact
                    # span.  Do not add a second surface-form label, but keep
                    # generic extraction available for other named pathways
                    # in the same source statement.
                    if any(start < match.end() and match.start() < end for start, end in known_spans):
                        continue
                    token = match.group(1).strip()
                    if token.casefold() in _GENERIC_PATHWAY_NOISE:
                        continue
                    name = f"{token} signaling pathway" if "signaling" in match.group(0).casefold() else f"{token} pathway"
                    directions.setdefault(name, set()).add(
                        cls._pathway_direction(sentence, match.start(), match.end())
                    )
        labels: list[str] = []
        for name in sorted(directions):
            observed = directions[name]
            # A directional observation is more informative than an untyped
            # mention of the same pathway.  Preserve opposed directions rather
            # than silently reconciling them.
            if "activated" in observed: labels.append(f"{name} (activated)")
            if "inhibited" in observed: labels.append(f"{name} (inhibited)")
            if not observed.intersection({"activated", "inhibited"}): labels.append(f"{name} (regulation direction unclear)")
        return labels

    @classmethod
    def _merge_catalogue_contexts(cls, row: dict[str, Any], fusion_id: str = "") -> None:
        evidence_texts = row.pop("evidence_texts", []) or []
        evidence_paragraphs = row.pop("evidence_paragraphs", []) or []
        article_titles = row.pop("article_titles", []) or []
        source_texts = [
            *evidence_texts,
            *evidence_paragraphs,
            *cls._fusion_specific_titles(article_titles, fusion_id),
        ]
        contexts = row.pop("cancer_contexts", []) or []
        # Disease facets require a direct affirmative fusion statement.  Do
        # not derive them from article titles, broad co-mentions, or generic
        # source text; each of those caused false contexts in the catalogue.
        row["cancers"] = cls._positive_cancer_contexts(
            contexts, fusion_id
        )
        # Do not display a pre-extracted pathway field unless the normalized
        # label can be reconstructed from cited sentence/paragraph/title text.
        # This keeps a displayed pathway searchable in the evidence pane.
        row["pathways"] = cls._canonical_pathways(source_texts)
        row["drugs"], row["treatment_contexts"] = cls._therapy_contexts(contexts, fusion_id)

    @classmethod
    def _merge_catalogue_entities(cls, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Merge only explicit, audited duplicate literature fusion entities."""
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            canonical_id = cls._literature_fusion_id(row.get("normalized_id") or row.get("fusion_name"))
            entry = grouped.setdefault(canonical_id, {
                "entity_ids": [], "article_ids": [], "claim_ids": [],
                "article_titles": [], "evidence_texts": [], "evidence_paragraphs": [],
                "cancer_contexts": [],
            })
            entry["entity_ids"].append(row.get("entity_id"))
            # The fallback keeps compatibility with lightweight test/mocked
            # records; production rows always carry the real IDs above.
            entity_key = str(row.get("entity_id") or canonical_id)
            entry["article_ids"].extend(
                row.get("article_ids") or
                [f"{entity_key}:article:{index}" for index in range(int(row.get("article_count") or 0))]
            )
            entry["claim_ids"].extend(
                row.get("claim_ids") or
                [f"{entity_key}:claim:{index}" for index in range(int(row.get("evidence_count") or 0))]
            )
            for field in ("article_titles", "evidence_texts", "evidence_paragraphs", "cancer_contexts"):
                entry[field].extend(row.get(field) or [])

        merged: list[dict[str, Any]] = []
        for canonical_id, entry in grouped.items():
            # Keep the public identifier canonical even when only the historic
            # source entity was present in the database.
            entry["entity_id"] = "|".join(sorted(str(value) for value in entry.pop("entity_ids") if value))
            entry["fusion_name"] = canonical_id.replace("|", "--")
            entry["normalized_id"] = canonical_id
            entry["gene_pair_id"] = canonical_id
            article_ids = {str(value) for value in entry.pop("article_ids") if value}
            claim_ids = {str(value) for value in entry.pop("claim_ids") if value}
            entry["article_count"] = len(article_ids)
            entry["evidence_count"] = len(claim_ids)
            cls._merge_catalogue_contexts(entry, canonical_id)
            merged.append(entry)
        return merged

    @classmethod
    def _merge_catalogue_summaries(cls, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Merge catalogue counts without materialising article/claim ID lists."""
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            canonical_id = cls._literature_fusion_id(row.get("normalized_id") or row.get("fusion_name"))
            entry = grouped.setdefault(canonical_id, {
                "entity_ids": [], "article_count": 0, "evidence_count": 0,
            })
            if row.get("entity_id"):
                entry["entity_ids"].append(str(row["entity_id"]))
            entry["article_count"] += int(row.get("article_count") or 0)
            entry["evidence_count"] += int(row.get("evidence_count") or 0)

        summaries: list[dict[str, Any]] = []
        for canonical_id, entry in grouped.items():
            summaries.append({
                "entity_id": "|".join(sorted(set(entry["entity_ids"]))),
                "fusion_name": canonical_id.replace("|", "--"),
                "normalized_id": canonical_id,
                "gene_pair_id": canonical_id,
                "article_count": entry["article_count"],
                "evidence_count": entry["evidence_count"],
            })
        return summaries

    @staticmethod
    def _matches_catalogue_filters(row: dict[str, Any], cancer: str, pathway: str, drug: str) -> bool:
        def normalized(value: str) -> str:
            raw = str(value or "").strip().casefold()
            return _CHINESE_FILTER_ALIASES.get(raw, raw)

        def matches(query: str, values: list[Any]) -> bool:
            query = normalized(query)
            return not query or any(query in str(value).casefold() for value in values)

        return (matches(cancer, row.get("cancers") or [])
                and matches(pathway, row.get("pathways") or [])
                and matches(drug, row.get("drugs") or []))

    def literature_fusions(
        self,
        query: str = "",
        cancer: str = "",
        pathway: str = "",
        drug: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List literature-derived fusion entities through a fixed, bounded query.

        This is deliberately a catalogue query rather than general Cypher access.
        Only source-grounded claims outside the audit layer contribute to the
        displayed disease/pathway/drug summaries.
        """
        filters = {
            # ``Session.run(query, **parameters)`` reserves ``query`` for its
            # Cypher argument.  Do not use that name for a Cypher parameter.
            "text_query": str(query or "").strip().lower(),
            "cancer": str(cancer or "").strip().lower(),
            "pathway": str(pathway or "").strip().lower(),
            "drug": str(drug or "").strip().lower(),
            "limit": max(1, min(int(limit), 100)),
            "offset": max(0, min(int(offset), 10_000)),
        }
        catalogue_details = """
        MATCH (e:Entity {entity_type:'fusion'})
        WHERE ($entity_ids IS NULL OR e.entity_id IN $entity_ids)
          AND ($text_query = '' OR toLower(coalesce(e.label, '')) CONTAINS $text_query
            OR toLower(coalesce(e.normalized_id, '')) CONTAINS $text_query)
        // Keep the two fan-outs in independent subqueries.  Combining these
        // OPTIONAL MATCH clauses creates one row for every article/claim pair
        // for a fusion before DISTINCT can collapse it.  Large literature
        // catalogues therefore stall even when the caller requests one item.
        CALL {
          WITH e
          OPTIONAL MATCH (a:Article)-[:MENTIONS]->(e)
          RETURN collect(DISTINCT a.canonical_id) AS article_ids,
            collect(DISTINCT a.title) AS article_titles
        }
        CALL {
          WITH e
          OPTIONAL MATCH (:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e)
          WHERE coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
          RETURN [item IN collect(DISTINCT c) WHERE item IS NOT NULL] AS claims
        }
        WITH e, article_ids, article_titles, claims,
          [item IN claims
            WHERE item.object_type = 'disease'
              AND item.object_id IS NOT NULL
              AND item.gating_codes IS NOT NULL
            | item] AS typed_context_claims,
          [item IN claims WHERE properties(item).cancer_type IS NOT NULL | properties(item).cancer_type] +
          [item IN claims WHERE item.predicate = 'DETECTED_IN' AND item.object_text IS NOT NULL | item.object_text] AS cancer_values,
          [item IN claims WHERE item.predicate = 'ASSOCIATED_WITH_PATHWAY' AND item.object_text IS NOT NULL | item.object_text] AS pathway_values,
          [item IN claims WHERE item.predicate = 'ASSOCIATED_WITH_DRUG_RESPONSE' AND item.object_text IS NOT NULL | item.object_text] AS drug_values
        WITH e, article_ids, article_titles, claims, typed_context_claims,
          reduce(values=[], item IN cancer_values |
            CASE WHEN trim(toString(item))='' OR item IN values THEN values ELSE values + item END) AS cancers,
          reduce(values=[], item IN pathway_values |
            CASE WHEN trim(toString(item))='' OR item IN values THEN values ELSE values + item END) AS pathways,
          reduce(values=[], item IN drug_values |
            CASE WHEN trim(toString(item))='' OR item IN values THEN values ELSE values + item END) AS drugs
        RETURN e.entity_id AS entity_id, e.label AS fusion_name, e.normalized_id AS normalized_id,
          size(article_ids) AS article_count, size(claims) AS evidence_count,
          article_ids AS article_ids,
          [item IN claims | item.claim_id] AS claim_ids,
          cancers[0..12] AS cancers, pathways[0..12] AS pathways, drugs[0..12] AS drugs,
          [item IN claims WHERE item.evidence_sentence IS NOT NULL | item.evidence_sentence][0..80] AS evidence_texts,
          [item IN claims WHERE item.evidence_paragraph IS NOT NULL | item.evidence_paragraph][0..80] AS evidence_paragraphs,
          // Preserve all audited disease contexts ahead of the bounded legacy
          // sample.  `collect(DISTINCT c)` has no stable order, so slicing it
          // first could hide a valid later backfill and reactivate the noisy
          // free-text fallback in the Python layer.
          [item IN typed_context_claims | {predicate:item.predicate, object_type:item.object_type,
            object_id:item.object_id, object_text:item.object_text, cancer_type:item.cancer_type,
            gating_codes:item.gating_codes, polarity:item.polarity,
            evidence_sentence:item.evidence_sentence,
            evidence_paragraph:item.evidence_paragraph}] +
          [item IN claims
            WHERE NOT (item.object_type = 'disease'
              AND item.object_id IS NOT NULL
              AND item.gating_codes IS NOT NULL)
            | {predicate:item.predicate, object_type:item.object_type,
              object_id:item.object_id, object_text:item.object_text, cancer_type:item.cancer_type,
              gating_codes:item.gating_codes, polarity:item.polarity,
              evidence_sentence:item.evidence_sentence,
              evidence_paragraph:item.evidence_paragraph}][0..160] AS cancer_contexts,
          article_titles[0..80] AS article_titles
        ORDER BY article_count DESC, evidence_count DESC, fusion_name ASC
        LIMIT 10000
        """
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            # Faceted requests must inspect source text to apply their
            # evidence-grounded filters.  The unfiltered landing page, by
            # contrast, first obtains counts only, then hydrates just the
            # requested page.  This keeps the first visible catalogue page
            # independent of the total number of literature claims.
            has_context_filters = any(filters[name] for name in ("cancer", "pathway", "drug"))
            if has_context_filters:
                rows = [record.data() for record in session.run(
                    catalogue_details, entity_ids=None, **filters
                )]
            else:
                summary_query = """
                MATCH (e:Entity {entity_type:'fusion'})
                WHERE ($text_query = '' OR toLower(coalesce(e.label, '')) CONTAINS $text_query
                  OR toLower(coalesce(e.normalized_id, '')) CONTAINS $text_query)
                OPTIONAL MATCH (a:Article)-[:MENTIONS]->(e)
                WITH e, count(DISTINCT a) AS article_count
                CALL {
                  WITH e
                  OPTIONAL MATCH (:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e)
                  WHERE coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
                  RETURN count(DISTINCT c) AS evidence_count
                }
                RETURN e.entity_id AS entity_id, e.label AS fusion_name, e.normalized_id AS normalized_id,
                  article_count, evidence_count
                """
                summaries = self._merge_catalogue_summaries(
                    [record.data() for record in session.run(summary_query, **filters)]
                )
                summaries.sort(key=lambda row: (
                    -int(row["article_count"]), -int(row["evidence_count"]), row["fusion_name"],
                ))
                total = len(summaries)
                page_summaries = summaries[filters["offset"]:filters["offset"] + filters["limit"]]
                entity_ids = [
                    entity_id
                    for row in page_summaries
                    for entity_id in row["entity_id"].split("|")
                    if entity_id
                ]
                detail_rows = [record.data() for record in session.run(
                    catalogue_details, entity_ids=entity_ids, **filters
                )] if entity_ids else []
                detailed_by_pair = {
                    row["gene_pair_id"]: row for row in self._merge_catalogue_entities(detail_rows)
                }
                rows = [detailed_by_pair.get(row["gene_pair_id"], row) for row in page_summaries]
                return {
                    "fusions": rows,
                    "total": total,
                    "scope": {"limit": filters["limit"], "offset": filters["offset"], "returned": len(rows)},
                }
        rows = self._merge_catalogue_entities(rows)
        rows = [row for row in rows if self._matches_catalogue_filters(
            row, filters["cancer"], filters["pathway"], filters["drug"]
        )]
        total = len(rows)
        rows = rows[filters["offset"]:filters["offset"] + filters["limit"]]
        return {
            "fusions": rows,
            "total": total,
            "scope": {"limit": filters["limit"], "offset": filters["offset"], "returned": len(rows)},
        }

    def literature_catalogue_metrics(self) -> dict[str, Any]:
        """Return deduplicated, source-grounded catalogue totals for the homepage."""
        fusion_query = """
        MATCH (e:Entity {entity_type:'fusion'})
        RETURN e.label AS fusion_name, e.normalized_id AS normalized_id
        """
        facet_query = """
        MATCH (:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(:Entity {entity_type:'fusion'})
        WHERE coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
          AND c.predicate IN ['DETECTED_IN','ASSOCIATED_WITH_CLINICAL_CONTEXT',
            'ASSOCIATED_WITH_DRUG_RESPONSE','ASSOCIATED_WITH_PATHWAY']
          AND trim(coalesce(c.object_text, '')) <> ''
        RETURN DISTINCT c.predicate AS predicate, trim(c.object_text) AS value
        """
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            fusion_rows = [record.data() for record in session.run(fusion_query)]
            facet_rows = [record.data() for record in session.run(facet_query)]

        fusion_ids = {
            self._literature_fusion_id(row.get("normalized_id") or row.get("fusion_name"))
            for row in fusion_rows if row.get("normalized_id") or row.get("fusion_name")
        }

        cancer_count = len(self._canonical_cancers([
            row["value"] for row in facet_rows if row.get("predicate") == "DETECTED_IN"
        ]))
        pathway_count = len(self._canonical_pathways([
            row["value"] for row in facet_rows if row.get("predicate") == "ASSOCIATED_WITH_PATHWAY"
        ]))
        drug_text = "\n".join(
            str(row["value"]) for row in facet_rows if row.get("predicate") == "ASSOCIATED_WITH_DRUG_RESPONSE"
        ).casefold()
        drug_count = sum(bool(re.search(rf"\b{re.escape(drug)}\b", drug_text)) for drug in _DRUG_TARGETS)

        return {
            "unique_fusion_gene_pair_count": len(fusion_ids),
            "unique_cancer_count": cancer_count,
            "unique_drug_count": drug_count,
            "unique_pathway_count": pathway_count,
            "catalogue_updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "catalogue_deduplication": {
                "fusion_gene_pairs": "canonical direction-preserving fusion identity",
                "cancers_drugs_pathways": "case-insensitive normalized source-grounded labels",
            },
        }

    def literature_fusion_profile(
        self,
        gene_pair_id: str,
        claim_query: str = "",
        claim_limit: int = 10,
        claim_offset: int = 0,
        article_limit: int = 10,
        article_offset: int = 0,
    ) -> dict[str, Any] | None:
        """Return one literature-only fusion profile with source provenance."""
        normalized_id = self._literature_fusion_id(gene_pair_id)
        source_gene_pair_ids = self._literature_fusion_source_ids(normalized_id)
        entity_query = """
        MATCH (e:Entity {entity_type:'fusion'})
        WHERE replace(replace(toUpper(coalesce(e.normalized_id, e.label)), '--', '|'), '::', '|') IN $source_gene_pair_ids
        RETURN collect(DISTINCT e.entity_id) AS entity_ids
        """
        claim_filter = """
          AND ($claim_text = ''
            OR toLower(coalesce(c.predicate, '')) CONTAINS $claim_text
            OR toLower(coalesce(c.object_text, '')) CONTAINS $claim_text
            OR toLower(coalesce(c.evidence_sentence, '')) CONTAINS $claim_text
            OR toLower(coalesce(c.evidence_paragraph, '')) CONTAINS $claim_text
            OR toLower(coalesce(a.title, '')) CONTAINS $claim_text)
        """
        claims_query = f"""
        MATCH (a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity)
        WHERE e.entity_id IN $entity_ids
          AND coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
        {claim_filter}
        RETURN c.claim_id AS claim_id, c.predicate AS predicate, c.object_text AS object_text,
          c.cancer_type AS cancer_type, c.evidence_type AS evidence_type, c.polarity AS polarity,
          c.assertion_status AS assertion_status, c.graph_layer AS graph_layer,
          c.evidence_sentence AS evidence_sentence, c.evidence_paragraph AS evidence_paragraph,
          c.study_design AS study_design, c.outcome AS outcome,
          a.canonical_id AS article_id, a.title AS title, a.doi AS doi, a.pmid AS pmid,
          a.journal AS journal, a.publication_date AS publication_date
        ORDER BY coalesce(a.publication_date, '') DESC, c.claim_id ASC
        SKIP $claim_offset LIMIT $claim_limit
        """
        claim_total_query = f"""
        MATCH (a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity)
        WHERE e.entity_id IN $entity_ids
          AND coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
        {claim_filter}
        RETURN count(c) AS total
        """
        articles_query = """
        MATCH (a:Article)-[:MENTIONS]->(e:Entity)
        WHERE e.entity_id IN $entity_ids
        OPTIONAL MATCH (a)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e)
        WITH a, count(DISTINCT CASE WHEN coalesce(c.graph_layer, '') <> 'AUDIT_ONLY' THEN c END) AS evidence_count
        RETURN a.canonical_id AS article_id, a.title AS title, a.doi AS doi, a.pmid AS pmid,
          a.journal AS journal, a.publication_date AS publication_date, evidence_count
        ORDER BY coalesce(a.publication_date, '') DESC, article_id ASC
        SKIP $article_offset LIMIT $article_limit
        """
        article_total_query = """
        MATCH (a:Article)-[:MENTIONS]->(e:Entity)
        WHERE e.entity_id IN $entity_ids
        RETURN count(DISTINCT a) AS total
        """
        contexts_query = """
        MATCH (a:Article)-[:ASSERTS]->(c:Claim)-[:ABOUT]->(e:Entity)
        WHERE e.entity_id IN $entity_ids
          AND coalesce(c.graph_layer, '') <> 'AUDIT_ONLY'
        RETURN c.predicate AS predicate, c.object_type AS object_type, c.object_id AS object_id,
          c.object_text AS object_text, c.cancer_type AS cancer_type, c.gating_codes AS gating_codes,
          c.polarity AS polarity,
          c.evidence_sentence AS evidence_sentence, c.evidence_paragraph AS evidence_paragraph,
          a.title AS title
        """
        atlas_query = """
        MATCH (g:GenePair)
        WHERE replace(replace(toUpper(g.gene_pair_id), '--', '|'), '::', '|') = $gene_pair_id
        OPTIONAL MATCH (s:Sample)-[:OBSERVED_GENE_PAIR]->(g)
        RETURN g.gene_pair_id AS gene_pair_id, g.fusion_name AS fusion_name,
          count(DISTINCT s) AS observed_sample_count
        LIMIT 1
        """
        with self.driver.session(database=self.database, default_access_mode="READ") as session:
            entity_record = session.run(
                entity_query, source_gene_pair_ids=source_gene_pair_ids
            ).single()
            if entity_record is None or not entity_record["entity_ids"]:
                return None
            entity_ids = entity_record["entity_ids"]
            entity = {
                "entity_id": "|".join(sorted(entity_ids)),
                "fusion_name": normalized_id.replace("|", "--"),
                "normalized_id": normalized_id,
            }
            parameters = {
                "entity_ids": entity_ids,
                "claim_text": claim_query.strip().lower(),
                "claim_limit": claim_limit,
                "claim_offset": claim_offset,
                "article_limit": article_limit,
                "article_offset": article_offset,
            }
            claims = [record.data() for record in session.run(claims_query, **parameters)]
            claim_total_record = session.run(claim_total_query, **parameters).single()
            articles = [record.data() for record in session.run(articles_query, **parameters)]
            article_total_record = session.run(article_total_query, **parameters).single()
            contexts = [record.data() for record in session.run(contexts_query, entity_ids=entity_ids)]
            atlas_record = session.run(atlas_query, gene_pair_id=normalized_id).single()
        for collection in (claims, articles):
            for item in collection:
                item["doi_url"] = f"https://doi.org/{item['doi']}" if item.get("doi") else None
                item["pubmed_url"] = f"https://pubmed.ncbi.nlm.nih.gov/{item['pmid']}/" if item.get("pmid") else None
        typed_context = {
            "cancers": [],
            "pathways": [item.get("object_text") for item in contexts
                         if item.get("predicate") == "ASSOCIATED_WITH_PATHWAY" and item.get("object_text")],
            "drugs": [item.get("object_text") for item in contexts
                      if item.get("predicate") == "ASSOCIATED_WITH_DRUG_RESPONSE" and item.get("object_text")],
            "evidence_texts": [item.get("evidence_sentence") for item in contexts if item.get("evidence_sentence")],
            "evidence_paragraphs": [item.get("evidence_paragraph") for item in contexts if item.get("evidence_paragraph")],
            "article_titles": [item.get("title") for item in contexts if item.get("title")],
            "cancer_contexts": contexts,
        }
        self._merge_catalogue_contexts(typed_context, normalized_id)
        return {
            "fusion": {**entity, "gene_pair_id": normalized_id},
            "claims": claims,
            "articles": articles,
            "atlas": atlas_record.data() if atlas_record is not None else None,
            "summary": {
                "article_count": int(article_total_record["total"] or 0) if article_total_record else 0,
                "evidence_count": int(claim_total_record["total"] or 0) if claim_total_record else 0,
                "cancers": typed_context["cancers"],
                "pathways": typed_context["pathways"],
                "drugs": typed_context["drugs"],
                "treatment_contexts": typed_context["treatment_contexts"],
            },
            "claim_scope": {"limit": claim_limit, "offset": claim_offset, "returned": len(claims),
                            "total": int(claim_total_record["total"] or 0) if claim_total_record else 0,
                            "query": claim_query},
            "article_scope": {"limit": article_limit, "offset": article_offset, "returned": len(articles),
                              "total": int(article_total_record["total"] or 0) if article_total_record else 0},
        }

