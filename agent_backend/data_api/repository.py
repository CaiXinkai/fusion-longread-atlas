"""Read-only SQLite repository used only by the internal data API."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .semantic_catalog import METRICS


MAX_PAGE_SIZE = 100
MAX_COMPARE_IDS = 10


def _normalized_cell_line(value: Any) -> str:
    """Return the shared punctuation-insensitive cell-line comparison key."""
    return re.sub(r"[\s_\-–—]+", "", str(value or "")).casefold()


CELL_LINE_NORMALIZED_SQL = (
    "LOWER(REPLACE(REPLACE(REPLACE(REPLACE(s.cell_line,'-',''),' ',''),'–',''),'—',''))"
)


class QueryTimeoutError(RuntimeError):
    pass


class ReadOnlyRepository:
    def __init__(
        self,
        database: str | Path,
        query_timeout_seconds: float = 10.0,
        semantic_database: str | Path | None = None,
        local_database: str | Path | None = None,
    ):
        self.database = Path(database).resolve()
        self.query_timeout_seconds = max(0.1, float(query_timeout_seconds))
        if not self.database.is_file():
            raise FileNotFoundError(self.database)
        # The immutable source release can live on a slow mounted volume.  A
        # byte-for-byte local snapshot is an optional read acceleration for
        # all reviewed endpoints, unlike the narrower semantic aggregate
        # cache.  It is usable only after release-identity verification.
        self.read_database = self.database
        self._local_core_cache = {
            "status": "disabled" if not local_database else "unavailable",
            "source": "core_database",
        }
        if local_database:
            candidate = Path(local_database).expanduser().resolve()
            if not candidate.is_file():
                self._local_core_cache["status"] = "missing"
            elif self._same_release(self.database, candidate):
                self.read_database = candidate
                self._local_core_cache = {"status": "active", "source": "local_core_snapshot"}
            else:
                self._local_core_cache["status"] = "stale_or_invalid"
        # A semantic cache is an optional performance optimisation.  It must
        # never turn a cleared /dev/shm directory into an API outage: the core
        # release remains authoritative and is always the safe fallback.
        self.semantic_database = self.read_database
        self._semantic_cache = {
            "status": "disabled" if not semantic_database else "unavailable",
            "source": "core_database",
        }
        if semantic_database:
            candidate = Path(semantic_database).expanduser().resolve()
            if not candidate.is_file():
                self._semantic_cache["status"] = "missing"
            elif self._same_release(self.database, candidate):
                self.semantic_database = candidate
                self._semantic_cache = {"status": "active", "source": "local_semantic_cache"}
            else:
                self._semantic_cache["status"] = "stale_or_invalid"

    @staticmethod
    def _release_identity(database: Path) -> tuple[str, str, str] | None:
        """Return the immutable-release fields shared by core and cache."""
        uri = f"file:{database.as_posix()}?mode=ro&immutable=1"
        try:
            with sqlite3.connect(uri, uri=True, timeout=2.0) as connection:
                row = connection.execute(
                    "SELECT run_id,schema_version,source_fingerprint "
                    "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        except sqlite3.DatabaseError:
            return None
        if not row or any(value is None for value in row):
            return None
        return tuple(str(value) for value in row)

    @classmethod
    def _same_release(cls, core: Path, cache: Path) -> bool:
        core_identity = cls._release_identity(core)
        return bool(core_identity and core_identity == cls._release_identity(cache))

    def semantic_cache_metadata(self) -> dict[str, str]:
        """Safe cache state for health/readiness responses; never expose paths."""
        return dict(self._semantic_cache)

    def local_core_cache_metadata(self) -> dict[str, str]:
        """Safe status for the optional all-endpoint local core snapshot."""
        return dict(self._local_core_cache)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._connect_database(self.read_database) as connection:
            yield connection

    @contextmanager
    def semantic_connect(self) -> Iterator[sqlite3.Connection]:
        """Connect to the optional local cache used only for semantic aggregates."""
        database = self.semantic_database
        # /dev/shm can be cleared while an API process is alive.  A later
        # cache rebuild is atomic, but a vanished cache must not make the
        # aggregate endpoint unavailable in the meantime.
        if database != self.read_database and not database.is_file():
            self.semantic_database = self.read_database
            self._semantic_cache = {"status": "missing", "source": "core_database"}
            database = self.read_database
        with self._connect_database(database) as connection:
            yield connection

    @contextmanager
    def _connect_database(self, database: Path) -> Iterator[sqlite3.Connection]:
        uri = f"file:{database.as_posix()}?mode=ro&immutable=1"
        connection = sqlite3.connect(uri, uri=True, timeout=2.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        deadline = time.monotonic() + self.query_timeout_seconds
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        # The progress handler runs only between SQLite VM instructions.  A
        # query reading from the deployed network-mounted immutable database
        # can spend substantial wall-clock time inside an individual read,
        # during which the handler is not called.  Interrupt from a daemon
        # timer as well, so the API's reviewed budget is a real wall-clock
        # bound rather than merely an instruction-count approximation.
        interrupt_timer = threading.Timer(self.query_timeout_seconds, connection.interrupt)
        interrupt_timer.daemon = True
        interrupt_timer.start()
        try:
            yield connection
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise QueryTimeoutError("Database query exceeded its time limit") from exc
            raise
        finally:
            interrupt_timer.cancel()
            connection.set_progress_handler(None, 0)
            connection.close()

    @staticmethod
    def rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    def release(self, db: sqlite3.Connection) -> dict[str, Any]:
        row = db.execute(
            "SELECT run_id,created_at,schema_version,source_fingerprint "
            "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else {}

    def readiness(self) -> dict[str, Any]:
        required = {
            "pipeline_run", "sample", "gene_pair", "breakpoint", "isoform",
            "gene_pair_sample_call", "breakpoint_sample_call", "isoform_sample_call",
            "v_isoform_normal_evidence",
            "annotation_source", "entity_annotation",
            "v_evidence_graph_node", "v_evidence_graph_edge",
        }
        with self.connect() as db:
            objects = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
            )}
            missing = sorted(required - objects)
            # Full integrity_check is an offline deployment audit. Running it
            # in a readiness endpoint makes every probe scan the whole atlas.
            db.execute("SELECT 1").fetchone()
            release = self.release(db)
        return {
            "ready": not missing and bool(release),
            "missing_objects": missing,
            "integrity": "deferred_to_offline_audit",
            "release": release,
            "semantic_cache": self.semantic_cache_metadata(),
        }

    def metadata(self, include_normal_evidence: bool = False) -> dict[str, Any]:
        with self.connect() as db:
            counts = {
                table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                for table in ("sample", "gene_pair", "breakpoint", "isoform")
            }
            cancer_types = db.execute(
                "SELECT COUNT(DISTINCT cancer) FROM sample "
                "WHERE cohort='Cancer' AND COALESCE(cancer,'')<>''"
            ).fetchone()[0]
            cancer_cell_lines = db.execute(
                "SELECT COUNT(DISTINCT cell_line) FROM sample "
                "WHERE cohort='Cancer' AND COALESCE(cell_line,'')<>''"
            ).fetchone()[0]
            normal_states: dict[str, int] = {}
            if include_normal_evidence:
                # Do not aggregate the normal-evidence view here.  The view expands
                # every isoform through a LEFT JOIN, which is disproportionately
                # expensive when the database lives on shared/network storage.
                # isoform_normal_annotation is one row per annotated isoform, so the
                # missing rows can be derived from the two table counts directly.
                annotated_states = dict(db.execute(
                    "SELECT CASE "
                    "WHEN normal_detected=1 THEN 'DETECTED_EXACT_ISOFORM' "
                    "WHEN normal_match_level<>'NOT_DETECTED' THEN 'RELATED_EVIDENCE_ONLY' "
                    "ELSE 'NOT_DETECTED_IN_TESTED_NORMAL_DATA' END evidence_status, "
                    "COUNT(*) FROM isoform_normal_annotation GROUP BY evidence_status"
                ).fetchall())
                annotated_total = sum(annotated_states.values())
                normal_states = dict(annotated_states)
                untested = counts["isoform"] - annotated_total
                if untested:
                    normal_states["UNTESTED"] = untested
            release = self.release(db)
        return {
            "release": release,
            "counts": counts,
            "cancer_types": cancer_types,
            "cancer_cell_lines": cancer_cell_lines,
            "normal_evidence_states": normal_states,
        }

    def search_fusions(
        self,
        query: str = "",
        cancer: str = "",
        min_cell_lines: int = 0,
        normal_status: str | None = None,
        gene_type: str = "",
        limit: int = 10,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        offset = max(0, int(offset))
        candidate_clauses = ["1=1"]
        candidate_params: list[Any] = []
        if query.strip():
            candidate_clauses.append(
                "(g.fusion_name LIKE ? OR g.left_gene LIKE ? OR "
                "g.right_gene LIKE ? OR g.gene_pair_id LIKE ?)"
            )
            token = f"%{query.strip()}%"
            candidate_params.extend([token] * 4)
        if gene_type.strip():
            candidate_clauses.append(
                "EXISTS (SELECT 1 FROM gene_function_annotation gf "
                "WHERE gf.function_type=? AND gf.gene_symbol IN (g.left_gene,g.right_gene))"
            )
            candidate_params.append(gene_type.strip().upper())
        clauses = ["1=1"]
        params: list[Any] = []
        if cancer.strip():
            clauses.append(
                "EXISTS (SELECT 1 FROM gene_pair_sample_call gc "
                "JOIN sample sx ON sx.sample_id=gc.sample_id "
                "WHERE gc.gene_pair_id=g.gene_pair_id AND sx.cancer LIKE ?)"
            )
            params.append(f"%{cancer.strip()}%")
        clauses.append("COALESCE(obs.cancer_cell_line_count,0) >= ?")
        params.append(max(0, int(min_cell_lines)))
        if normal_status:
            clauses.append("COALESCE(norm.normal_status,'NOT_DETECTED_IN_TESTED_NORMAL_DATA') = ?")
            params.append(normal_status)
        candidate_where = " AND ".join(candidate_clauses)
        ctes = f"""
            WITH candidates AS (
              SELECT g.gene_pair_id,g.fusion_name,g.left_gene,g.right_gene
              FROM gene_pair g WHERE {candidate_where}
            ), structure AS (
              SELECT c.gene_pair_id,
                     (SELECT COUNT(*) FROM breakpoint b
                      WHERE b.gene_pair_id=c.gene_pair_id) breakpoint_count,
                     (SELECT COUNT(*) FROM isoform i
                      WHERE i.gene_pair_id=c.gene_pair_id) isoform_count
              FROM candidates c
            ), obs AS (
              SELECT calls.gene_pair_id,COUNT(DISTINCT calls.sample_id) cancer_sample_count,
                     COUNT(DISTINCT s.cell_line) cancer_cell_line_count,
                     SUM(calls.sample_support_reads) supporting_reads
              FROM candidates candidate
              JOIN gene_pair_sample_call calls
                ON calls.gene_pair_id=candidate.gene_pair_id
              JOIN sample s ON s.sample_id=calls.sample_id
              WHERE s.cohort='Cancer' GROUP BY calls.gene_pair_id
            ), norm AS (
              SELECT i.gene_pair_id,
                     SUM(CASE WHEN n.evidence_status='DETECTED_EXACT_ISOFORM' THEN 1 ELSE 0 END) normal_isoform_count,
                     CASE WHEN SUM(CASE WHEN n.evidence_status='DETECTED_EXACT_ISOFORM' THEN 1 ELSE 0 END)>0
                          THEN 'DETECTED_EXACT_ISOFORM'
                          WHEN SUM(CASE WHEN n.evidence_status='RELATED_EVIDENCE_ONLY' THEN 1 ELSE 0 END)>0
                          THEN 'RELATED_EVIDENCE_ONLY'
                          ELSE 'NOT_DETECTED_IN_TESTED_NORMAL_DATA' END normal_status
              FROM candidates candidate
              JOIN isoform i ON i.gene_pair_id=candidate.gene_pair_id
              JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id
              GROUP BY i.gene_pair_id
            )
        """
        where = " AND ".join(clauses)
        select = f"""
            SELECT g.gene_pair_id,g.fusion_name,g.left_gene,g.right_gene,
                   (SELECT GROUP_CONCAT(function_type) FROM gene_function_annotation WHERE gene_symbol=g.left_gene) left_gene_types,
                   (SELECT GROUP_CONCAT(function_type) FROM gene_function_annotation WHERE gene_symbol=g.right_gene) right_gene_types,
                   st.breakpoint_count,st.isoform_count,
                   COALESCE(obs.cancer_sample_count,0) cancer_sample_count,
                   COALESCE(obs.cancer_cell_line_count,0) cancer_cell_line_count,
                   COALESCE(obs.supporting_reads,0) supporting_reads,
                   COALESCE(norm.normal_isoform_count,0) normal_isoform_count,
                   COALESCE(norm.normal_status,'NOT_DETECTED_IN_TESTED_NORMAL_DATA') normal_evidence_status
            FROM candidates g JOIN structure st ON st.gene_pair_id=g.gene_pair_id
            LEFT JOIN obs ON obs.gene_pair_id=g.gene_pair_id
            LEFT JOIN norm ON norm.gene_pair_id=g.gene_pair_id WHERE {where}
        """
        with self.connect() as db:
            all_params = [*candidate_params, *params]
            total = db.execute(ctes + f"SELECT COUNT(*) FROM ({select})", all_params).fetchone()[0]
            rows = self.rows(db.execute(
                ctes + select + " ORDER BY cancer_cell_line_count DESC,supporting_reads DESC,g.fusion_name LIMIT ? OFFSET ?",
                [*all_params, limit, offset],
            ))
            release = self.release(db)
        return rows, total, release

    def rank_isoforms_by_cancer_cell_lines(
        self, limit: int = 10
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Rank isoforms by distinct cancer cell lines with observed calls."""
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        with self.connect() as db:
            rows = self.rows(db.execute(
                "SELECT i.isoform_id,i.gene_pair_id,i.fusion_name,i.left_gene,i.right_gene,"
                "i.splice_type,COUNT(DISTINCT s.cell_line) cancer_cell_line_count,"
                "COUNT(DISTINCT c.sample_id) cancer_sample_count,"
                "SUM(c.sample_support_reads) supporting_reads "
                "FROM isoform_sample_call c "
                "JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN isoform i ON i.isoform_id=c.isoform_id "
                "WHERE s.cohort='Cancer' AND COALESCE(s.cell_line,'')<>'' "
                "GROUP BY i.isoform_id "
                "ORDER BY cancer_cell_line_count DESC,cancer_sample_count DESC,"
                "supporting_reads DESC,i.isoform_id LIMIT ?",
                (limit,),
            ))
            release = self.release(db)
        return rows, release

    def rank_entities(
        self, entity_level: str, metric: str, limit: int = 10
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        specs = {
            "gene_pair": ("gene_pair_sample_call", "gene_pair", "gene_pair_id"),
            "breakpoint": ("breakpoint_sample_call", "breakpoint", "breakpoint_id"),
            "isoform": ("isoform_sample_call", "isoform", "isoform_id"),
        }
        metrics = {
            "cancer_cell_lines": "COUNT(DISTINCT s.cell_line)",
            "cancer_samples": "COUNT(DISTINCT c.sample_id)",
            "supporting_reads": "SUM(c.sample_support_reads)",
        }
        if entity_level not in specs or metric not in metrics:
            raise ValueError("Unsupported ranking configuration")
        calls, entities, identifier = specs[entity_level]
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        with self.connect() as db:
            rows = self.rows(db.execute(
                f"SELECT e.{identifier},e.gene_pair_id,e.fusion_name,e.left_gene,e.right_gene,"
                f"COUNT(DISTINCT s.cell_line) cancer_cell_line_count,"
                f"COUNT(DISTINCT c.sample_id) cancer_sample_count,"
                f"SUM(c.sample_support_reads) supporting_reads,{metrics[metric]} ranking_value "
                f"FROM {calls} c JOIN sample s ON s.sample_id=c.sample_id "
                f"JOIN {entities} e ON e.{identifier}=c.{identifier} "
                "WHERE s.cohort='Cancer' GROUP BY e." + identifier + " "
                "ORDER BY ranking_value DESC,cancer_sample_count DESC,supporting_reads DESC,e."
                + identifier + " LIMIT ?",
                (limit,),
            ))
            release = self.release(db)
        return rows, release

    def cancer_landscape(
        self, cancer: str = "", limit: int = 20
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        filter_sql = " AND s.cancer LIKE ?" if cancer.strip() else ""
        parameters: list[Any] = [f"%{cancer.strip()}%"] if cancer.strip() else []
        sql = f"""
            WITH cohort AS (
              SELECT s.cancer,COUNT(DISTINCT s.sample_id) sample_count,
                     COUNT(DISTINCT s.cell_line) cell_line_count
              FROM sample s WHERE s.cohort='Cancer' AND COALESCE(s.cancer,'')<>''{filter_sql}
              GROUP BY s.cancer
            ), gp AS (
              SELECT s.cancer,COUNT(DISTINCT c.gene_pair_id) gene_pair_count
              FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
              WHERE s.cohort='Cancer'{filter_sql} GROUP BY s.cancer
            ), bp AS (
              SELECT s.cancer,COUNT(DISTINCT c.breakpoint_id) breakpoint_count
              FROM breakpoint_sample_call c JOIN sample s ON s.sample_id=c.sample_id
              WHERE s.cohort='Cancer'{filter_sql} GROUP BY s.cancer
            ), iso AS (
              SELECT s.cancer,COUNT(DISTINCT c.isoform_id) isoform_count
              FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id
              WHERE s.cohort='Cancer'{filter_sql} GROUP BY s.cancer
            )
            SELECT cohort.cancer,cohort.sample_count,cohort.cell_line_count,
                   COALESCE(gp.gene_pair_count,0) gene_pair_count,
                   COALESCE(bp.breakpoint_count,0) breakpoint_count,
                   COALESCE(iso.isoform_count,0) isoform_count
            FROM cohort LEFT JOIN gp USING(cancer) LEFT JOIN bp USING(cancer)
            LEFT JOIN iso USING(cancer)
            ORDER BY gene_pair_count DESC,isoform_count DESC,cohort.cancer LIMIT ?
        """
        with self.connect() as db:
            rows = self.rows(db.execute(sql, [*parameters, *parameters, *parameters, *parameters, limit]))
            release = self.release(db)
        return rows, release

    def gene_partners(self, gene: str, limit: int = 25) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        gene = gene.strip()
        if not gene:
            raise ValueError("A gene symbol is required")
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        with self.connect() as db:
            rows = self.rows(db.execute(
                "WITH candidates AS (SELECT * FROM gene_pair WHERE left_gene=? COLLATE NOCASE "
                "OR right_gene=? COLLATE NOCASE), obs AS ("
                "SELECT c.gene_pair_id,COUNT(DISTINCT s.cell_line) cancer_cell_line_count,"
                "COUNT(DISTINCT c.sample_id) cancer_sample_count,SUM(c.sample_support_reads) supporting_reads "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN candidates x ON x.gene_pair_id=c.gene_pair_id WHERE s.cohort='Cancer' "
                "GROUP BY c.gene_pair_id) SELECT x.gene_pair_id,x.fusion_name,x.left_gene,x.right_gene,"
                "CASE WHEN x.left_gene=? COLLATE NOCASE THEN x.right_gene ELSE x.left_gene END partner_gene,"
                "COALESCE(obs.cancer_cell_line_count,0) cancer_cell_line_count,"
                "COALESCE(obs.cancer_sample_count,0) cancer_sample_count,"
                "COALESCE(obs.supporting_reads,0) supporting_reads "
                "FROM candidates x LEFT JOIN obs ON obs.gene_pair_id=x.gene_pair_id "
                "ORDER BY cancer_cell_line_count DESC,supporting_reads DESC,x.fusion_name LIMIT ?",
                (gene, gene, gene, limit),
            ))
            release = self.release(db)
        return rows, release

    def cell_line_profile(self, cell_line: str, limit: int = 25) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        cell_line = cell_line.strip()
        if not cell_line:
            raise ValueError("A cell-line name is required")
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        normalized_match = (
            "(s.cell_line=? COLLATE NOCASE OR "
            "LOWER(REPLACE(REPLACE(s.cell_line,'-',''),' ',''))="
            "LOWER(REPLACE(REPLACE(?,'-',''),' ','')))"
        )
        with self.connect() as db:
            samples = self.rows(db.execute(
                "SELECT sample_id,cell_line,cancer,project,platform,mapped_reads FROM sample "
                "WHERE cohort='Cancer' AND (cell_line=? COLLATE NOCASE OR "
                "LOWER(REPLACE(REPLACE(cell_line,'-',''),' ',''))="
                "LOWER(REPLACE(REPLACE(?,'-',''),' ',''))) ORDER BY sample_id",
                (cell_line, cell_line),
            ))
            counts = dict(db.execute(
                "SELECT COUNT(DISTINCT c.sample_id) sample_count,"
                "COUNT(DISTINCT i.gene_pair_id) gene_pair_count,"
                "COUNT(DISTINCT i.breakpoint_id) breakpoint_count,"
                "COUNT(DISTINCT c.isoform_id) isoform_count "
                "FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN isoform i ON i.isoform_id=c.isoform_id "
                "WHERE s.cohort='Cancer' AND " + normalized_match,
                (cell_line, cell_line),
            ).fetchone())
            fusions = self.rows(db.execute(
                "SELECT g.gene_pair_id,g.fusion_name,g.left_gene,g.right_gene,"
                "COUNT(DISTINCT c.sample_id) sample_count,SUM(c.sample_support_reads) supporting_reads "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN gene_pair g ON g.gene_pair_id=c.gene_pair_id "
                "WHERE s.cohort='Cancer' AND (s.cell_line=? COLLATE NOCASE OR "
                "LOWER(REPLACE(REPLACE(s.cell_line,'-',''),' ',''))="
                "LOWER(REPLACE(REPLACE(?,'-',''),' ',''))) "
                "GROUP BY g.gene_pair_id ORDER BY sample_count DESC,supporting_reads DESC,g.fusion_name LIMIT ?",
                (cell_line, cell_line, limit),
            ))
            release = self.release(db)
        return {"cell_line": cell_line, "counts": counts, "samples": samples, "fusions": fusions}, release

    def compare_cell_lines(
        self, cell_lines: list[str]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        cleaned = [value.strip() for value in cell_lines if value.strip()]
        normalized = [value.replace("-", "").replace(" ", "").lower() for value in cleaned]
        if not 2 <= len(cleaned) <= 5 or len(set(normalized)) != len(normalized):
            raise ValueError("Provide 2 to 5 distinct cell-line names")
        match = "LOWER(REPLACE(REPLACE(s.cell_line,'-',''),' ',''))=?"
        profiles: list[dict[str, Any]] = []
        observed_sets: dict[str, set[str]] = {}
        with self.connect() as db:
            for requested, key in zip(cleaned, normalized):
                sample_count = db.execute(
                    "SELECT COUNT(DISTINCT s.sample_id) FROM sample s WHERE s.cohort='Cancer' AND " + match,
                    (key,),
                ).fetchone()[0]
                profile: dict[str, Any] = {"requested_cell_line": requested, "sample_count": sample_count}
                for label, table, identifier in (
                    ("gene_pair_count", "gene_pair_sample_call", "gene_pair_id"),
                    ("breakpoint_count", "breakpoint_sample_call", "breakpoint_id"),
                    ("isoform_count", "isoform_sample_call", "isoform_id"),
                ):
                    profile[label] = db.execute(
                        f"SELECT COUNT(DISTINCT c.{identifier}) FROM {table} c "
                        "JOIN sample s ON s.sample_id=c.sample_id WHERE s.cohort='Cancer' AND " + match,
                        (key,),
                    ).fetchone()[0]
                profile["total_gene_pair_support_reads"] = db.execute(
                    "SELECT COALESCE(SUM(c.sample_support_reads),0) FROM gene_pair_sample_call c "
                    "JOIN sample s ON s.sample_id=c.sample_id WHERE s.cohort='Cancer' AND " + match,
                    (key,),
                ).fetchone()[0]
                profiles.append(profile)
                observed_sets[requested] = {
                    item[0] for item in db.execute(
                        "SELECT DISTINCT c.gene_pair_id FROM gene_pair_sample_call c "
                        "JOIN sample s ON s.sample_id=c.sample_id WHERE s.cohort='Cancer' AND " + match,
                        (key,),
                    )
                }
            overlaps = []
            for index, left in enumerate(cleaned):
                for right in cleaned[index + 1:]:
                    shared = observed_sets[left] & observed_sets[right]
                    overlaps.append({
                        "left": left, "right": right, "shared_gene_pair_count": len(shared),
                        "left_only_gene_pair_count": len(observed_sets[left] - observed_sets[right]),
                        "right_only_gene_pair_count": len(observed_sets[right] - observed_sets[left]),
                    })
            release = self.release(db)
        return {"profiles": profiles, "pairwise_gene_pair_overlap": overlaps}, release

    def gene_pair_research_brief(
        self, gene_pair_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        with self.connect() as db:
            entity = db.execute(
                "SELECT * FROM gene_pair WHERE gene_pair_id=? OR fusion_name=? COLLATE NOCASE",
                (gene_pair_id, gene_pair_id.replace("|", "--")),
            ).fetchone()
            release = self.release(db)
            if entity is None:
                return None, release
            identifier = entity["gene_pair_id"]
            # Avoid v_gene_pair_evidence_summary here: SQLite can materialize
            # its annotation CTE for every gene pair before applying the outer
            # filter. Push the identifier into each aggregate instead.
            observation = db.execute(
                "SELECT MIN(c.run_id) run_id,COUNT(*) observation_count,"
                "COUNT(DISTINCT c.sample_id) cancer_sample_count,"
                "COUNT(DISTINCT NULLIF(trim(s.cell_line),'')) cancer_cell_line_count,"
                "COUNT(DISTINCT NULLIF(trim(s.cancer),'')) cancer_type_count,"
                "COALESCE(SUM(c.sample_support_reads),0) total_support_reads,"
                "SUM(CASE WHEN s.mapped_reads>0 THEN 1 ELSE 0 END) ffpm_evaluable_count,"
                "MAX(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads*1000000.0/s.mapped_reads END) max_reconstructed_ffpm,"
                "AVG(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads*1000000.0/s.mapped_reads END) mean_reconstructed_ffpm,"
                "CASE WHEN SUM(CASE WHEN s.mapped_reads>0 THEN s.mapped_reads ELSE 0 END)>0 "
                "THEN SUM(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads ELSE 0 END)*1000000.0/"
                "SUM(CASE WHEN s.mapped_reads>0 THEN s.mapped_reads ELSE 0 END) END pooled_reconstructed_ffpm "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id AND s.cohort='Cancer' "
                "WHERE c.gene_pair_id=?", (identifier,),
            ).fetchone()
            annotation = db.execute(
                "SELECT (SELECT COUNT(*) FROM breakpoint WHERE gene_pair_id=?) breakpoint_count,"
                "COUNT(DISTINCT i.isoform_id) isoform_count,COUNT(DISTINCT seq.isoform_id) sequence_isoform_count,"
                "SUM(CASE WHEN n.normal_detected=1 THEN 1 ELSE 0 END) normal_exact,"
                "SUM(CASE WHEN n.isoform_id IS NOT NULL AND COALESCE(n.normal_detected,0)<>1 "
                "AND n.normal_match_level<>'NOT_DETECTED' THEN 1 ELSE 0 END) normal_related,"
                "SUM(CASE WHEN n.isoform_id IS NOT NULL AND COALESCE(n.normal_detected,0)<>1 "
                "AND n.normal_match_level='NOT_DETECTED' THEN 1 ELSE 0 END) normal_not_detected "
                "FROM isoform i LEFT JOIN isoform_sequence seq ON seq.isoform_id=i.isoform_id "
                "LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id WHERE i.gene_pair_id=?",
                (identifier, identifier),
            ).fetchone()
            evidence = None
            if observation and observation["observation_count"]:
                evidence = dict(observation)
                evidence.update({
                    "gene_pair_id": identifier, "fusion_name": entity["fusion_name"],
                    "breakpoint_count": annotation["breakpoint_count"],
                    "isoform_count": annotation["isoform_count"],
                    "sequence_isoform_count": annotation["sequence_isoform_count"],
                })
                if annotation["normal_exact"]:
                    normal_status = "DETECTED_EXACT_ISOFORM"
                elif annotation["normal_related"]:
                    normal_status = "RELATED_EVIDENCE_ONLY"
                elif annotation["normal_not_detected"]:
                    normal_status = "NOT_DETECTED_IN_TESTED_NORMAL_DATA"
                else:
                    normal_status = "UNTESTED"
                evidence["normal_evidence_status"] = normal_status
                if evidence["cancer_type_count"] >= 2:
                    breadth = "BROAD_CANCER_CONTEXT"
                elif evidence["cancer_cell_line_count"] >= 2:
                    breadth = "RECURRENT_CELL_LINE_CONTEXT"
                elif evidence["cancer_sample_count"] >= 2:
                    breadth = "REPLICATED_SAMPLE_CONTEXT"
                else:
                    breadth = "SINGLE_SAMPLE_CONTEXT"
                evidence["observational_breadth"] = breadth
                complete = (
                    evidence["ffpm_evaluable_count"] == evidence["observation_count"]
                    and evidence["sequence_isoform_count"] == evidence["isoform_count"]
                    and evidence["isoform_count"] > 0 and normal_status != "UNTESTED"
                )
                if complete:
                    completeness = "COMPLETE"
                elif evidence["ffpm_evaluable_count"] > 0 or evidence["sequence_isoform_count"] > 0:
                    completeness = "PARTIAL"
                else:
                    completeness = "LIMITED"
                evidence["evidence_completeness"] = completeness
                if completeness != "COMPLETE":
                    evidence["evidence_tier"] = "OBSERVATIONAL_LIMITED"
                elif breadth == "BROAD_CANCER_CONTEXT":
                    evidence["evidence_tier"] = "OBSERVATIONAL_TIER_A"
                elif breadth in {"RECURRENT_CELL_LINE_CONTEXT", "REPLICATED_SAMPLE_CONTEXT"}:
                    evidence["evidence_tier"] = "OBSERVATIONAL_TIER_B"
                else:
                    evidence["evidence_tier"] = "OBSERVATIONAL_TIER_C"
            cancers = self.rows(db.execute(
                "SELECT s.cancer,COUNT(DISTINCT s.sample_id) sample_count,"
                "COUNT(DISTINCT s.cell_line) cell_line_count,SUM(c.sample_support_reads) supporting_reads "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "WHERE c.gene_pair_id=? AND s.cohort='Cancer' GROUP BY s.cancer "
                "ORDER BY sample_count DESC,supporting_reads DESC,s.cancer LIMIT 20", (identifier,),
            ))
            cell_lines = self.rows(db.execute(
                "SELECT s.cell_line,COUNT(DISTINCT s.sample_id) sample_count,"
                "SUM(c.sample_support_reads) supporting_reads FROM gene_pair_sample_call c "
                "JOIN sample s ON s.sample_id=c.sample_id WHERE c.gene_pair_id=? "
                "AND s.cohort='Cancer' AND COALESCE(s.cell_line,'')<>'' GROUP BY s.cell_line "
                "ORDER BY sample_count DESC,supporting_reads DESC,s.cell_line LIMIT 20", (identifier,),
            ))
            structure = dict(db.execute(
                "SELECT COUNT(DISTINCT b.breakpoint_id) breakpoint_count,"
                "COUNT(DISTINCT i.isoform_id) isoform_count,"
                "SUM(CASE WHEN i.splice_type='ONLY_REF_SPLICE' THEN 1 ELSE 0 END) reference_splice_isoform_count,"
                "SUM(CASE WHEN i.splice_type='INCL_NON_REF_SPLICE' THEN 1 ELSE 0 END) non_reference_splice_isoform_count "
                "FROM breakpoint b LEFT JOIN isoform i ON i.breakpoint_id=b.breakpoint_id "
                "WHERE b.gene_pair_id=?", (identifier,),
            ).fetchone())
            normal = self.rows(db.execute(
                "SELECT CASE WHEN n.isoform_id IS NULL THEN 'UNTESTED' "
                "WHEN n.normal_detected=1 THEN 'DETECTED_EXACT_ISOFORM' "
                "WHEN n.normal_match_level<>'NOT_DETECTED' THEN 'RELATED_EVIDENCE_ONLY' "
                "ELSE 'NOT_DETECTED_IN_TESTED_NORMAL_DATA' END evidence_status,"
                "COUNT(*) isoform_count FROM isoform i "
                "LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id "
                "WHERE i.gene_pair_id=? GROUP BY evidence_status ORDER BY isoform_count DESC",
                (identifier,),
            ))
        return {
            "identity": dict(entity), "evidence_profile": evidence,
            "cancer_contexts": cancers, "top_cell_lines": cell_lines,
            "structural_summary": structure, "normal_background": normal,
        }, release

    def cancer_context(
        self, cancer: str, limit: int = 10
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        cancer = cancer.strip()
        if not cancer:
            raise ValueError("A cancer label is required")
        limit = max(1, min(int(limit), 25))
        with self.connect() as db:
            counts = db.execute(
                "SELECT COUNT(DISTINCT sample_id) sample_count,COUNT(DISTINCT cell_line) cell_line_count "
                "FROM sample WHERE cohort='Cancer' AND cancer=? COLLATE NOCASE", (cancer,),
            ).fetchone()
            release = self.release(db)
            if not counts or counts["sample_count"] == 0:
                return None, release
            top = self.rows(db.execute(
                "SELECT g.gene_pair_id,g.fusion_name,COUNT(DISTINCT c.sample_id) sample_count,"
                "COUNT(DISTINCT s.cell_line) cell_line_count,SUM(c.sample_support_reads) supporting_reads "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN gene_pair g ON g.gene_pair_id=c.gene_pair_id "
                "WHERE s.cohort='Cancer' AND s.cancer=? COLLATE NOCASE GROUP BY g.gene_pair_id "
                "ORDER BY sample_count DESC,cell_line_count DESC,supporting_reads DESC LIMIT ?",
                (cancer, limit),
            ))
            restricted = db.execute(
                "WITH represented AS (SELECT c.gene_pair_id,COUNT(DISTINCT s.cancer) cancer_count,"
                "MAX(CASE WHEN s.cancer=? COLLATE NOCASE THEN 1 ELSE 0 END) in_target "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "WHERE s.cohort='Cancer' GROUP BY c.gene_pair_id) "
                "SELECT COUNT(*) FROM represented WHERE cancer_count=1 AND in_target=1", (cancer,),
            ).fetchone()[0]
        return {
            "cancer": cancer, **dict(counts), "database_restricted_gene_pair_count": restricted,
            "top_recurrent_gene_pairs": top,
        }, release

    def graph_neighborhood(
        self, entity_type: str, entity_id: str, limit: int = 50
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        allowed = {"gene", "gene_pair", "breakpoint", "isoform", "cancer", "cell_line"}
        if entity_type not in allowed:
            raise ValueError("Unsupported graph entity type")
        entity_id = entity_id.strip()
        if entity_type == "gene_pair":
            entity_id = entity_id.replace("--", "|")
        limit = max(1, min(int(limit), 100))
        with self.connect() as db:
            node = db.execute(
                "SELECT node_type,node_id,label FROM v_evidence_graph_node "
                "WHERE node_type=? AND node_id=? COLLATE NOCASE LIMIT 1",
                (entity_type, entity_id),
            ).fetchone()
            release = self.release(db)
            if node is None:
                return None, release
            edges = self.rows(db.execute(
                "SELECT source_type,source_id,edge_type,target_type,target_id,provenance,source_id_ref "
                "FROM v_evidence_graph_edge WHERE (source_type=? AND source_id=? COLLATE NOCASE) "
                "OR (target_type=? AND target_id=? COLLATE NOCASE) "
                "ORDER BY edge_type,source_type,source_id,target_type,target_id LIMIT ?",
                (entity_type, entity_id, entity_type, entity_id, limit),
            ))

            # Gene-pair exploration intentionally stops at two hops. This exposes
            # breakpoint/isoform evidence without turning a reviewed endpoint into
            # an unbounded graph traversal.
            if entity_type == "gene_pair" and len(edges) < limit:
                breakpoint_ids = sorted({
                    edge["target_id"] for edge in edges
                    if edge["source_type"] == "gene_pair"
                    and edge["source_id"].lower() == entity_id.lower()
                    and edge["target_type"] == "breakpoint"
                })
                if breakpoint_ids:
                    placeholders = ",".join("?" for _ in breakpoint_ids)
                    descendants = self.rows(db.execute(
                        "SELECT source_type,source_id,edge_type,target_type,target_id,provenance,source_id_ref "
                        f"FROM v_evidence_graph_edge WHERE source_type='breakpoint' AND source_id IN ({placeholders}) "
                        "ORDER BY edge_type,source_id,target_type,target_id LIMIT ?",
                        (*breakpoint_ids, limit - len(edges)),
                    ))
                    seen = {
                        (edge["source_type"], edge["source_id"], edge["edge_type"],
                         edge["target_type"], edge["target_id"], edge["source_id_ref"])
                        for edge in edges
                    }
                    for edge in descendants:
                        key = (
                            edge["source_type"], edge["source_id"], edge["edge_type"],
                            edge["target_type"], edge["target_id"], edge["source_id_ref"],
                        )
                        if key not in seen:
                            edges.append(edge)
                            seen.add(key)

            node_refs = {(entity_type, entity_id)}
            for edge in edges:
                if edge["source_type"] != "annotation":
                    node_refs.add((edge["source_type"], edge["source_id"]))
                if edge["target_type"] != "annotation":
                    node_refs.add((edge["target_type"], edge["target_id"]))
            ordered_refs = sorted(node_refs)
            node_terms = " OR ".join(
                "(node_type=? AND node_id=? COLLATE NOCASE)" for _ in ordered_refs
            )
            nodes = self.rows(db.execute(
                "SELECT node_type,node_id,label FROM v_evidence_graph_node WHERE "
                + node_terms + " ORDER BY node_type,label",
                tuple(value for ref in ordered_refs for value in ref),
            ))

            direct_annotations = self.rows(db.execute(
                "SELECT a.annotation_type,a.annotation_value,a.evidence_level,a.source_record_id,"
                "s.source_id,s.source_name,s.source_version,s.source_url,s.source_license,"
                "s.retrieved_at,s.citation FROM entity_annotation a "
                "JOIN annotation_source s ON s.source_id=a.source_id "
                "WHERE a.entity_type=? AND a.entity_id=? COLLATE NOCASE "
                "ORDER BY a.annotation_type,s.source_name,a.annotation_value LIMIT ?",
                (entity_type, entity_id, limit),
            )) if entity_type in {"gene", "gene_pair", "breakpoint", "isoform"} else []

            annotatable_refs = [
                ref for ref in ordered_refs
                if ref[0] in {"gene", "gene_pair", "breakpoint", "isoform"}
            ]
            neighborhood_annotations: list[dict[str, Any]] = []
            if annotatable_refs:
                annotation_terms = " OR ".join(
                    "(a.entity_type=? AND a.entity_id=? COLLATE NOCASE)"
                    for _ in annotatable_refs
                )
                neighborhood_annotations = self.rows(db.execute(
                    "SELECT a.entity_type,a.entity_id,a.annotation_type,a.annotation_value,"
                    "a.evidence_level,a.source_record_id,s.source_id,s.source_name,"
                    "s.source_version,s.source_url,s.source_license,s.retrieved_at,s.citation "
                    "FROM entity_annotation a JOIN annotation_source s ON s.source_id=a.source_id "
                    "WHERE " + annotation_terms +
                    " ORDER BY a.entity_type,a.entity_id,a.annotation_type,s.source_name,a.annotation_value LIMIT ?",
                    (*tuple(value for ref in annotatable_refs for value in ref), limit),
                ))

            database_annotation_count = db.execute(
                "SELECT COUNT(*) FROM entity_annotation"
            ).fetchone()[0]
            imported_source_count = db.execute(
                "SELECT COUNT(*) FROM annotation_source"
            ).fetchone()[0]
            has_neighborhood_annotation = any(
                row["entity_type"].lower() != entity_type.lower()
                or row["entity_id"].lower() != entity_id.lower()
                for row in neighborhood_annotations
            )
            if database_annotation_count == 0:
                annotation_status = "NOT_IMPORTED"
            elif direct_annotations and has_neighborhood_annotation:
                annotation_status = "CENTER_AND_NEIGHBORHOOD_ANNOTATED"
            elif direct_annotations:
                annotation_status = "CENTER_ANNOTATED"
            elif has_neighborhood_annotation:
                annotation_status = "NEIGHBORHOOD_ANNOTATED"
            else:
                annotation_status = "NO_ANNOTATION_IN_RETURNED_NEIGHBORHOOD"

            evidence_summary: dict[str, Any] | None = None
            structural_summary: dict[str, Any] | None = None
            normal_background: list[dict[str, Any]] = []
            if entity_type == "gene_pair":
                summary = db.execute(
                    "SELECT * FROM v_gene_pair_evidence_summary WHERE gene_pair_id=? COLLATE NOCASE",
                    (entity_id,),
                ).fetchone()
                evidence_summary = dict(summary) if summary else None
                structural_summary = dict(db.execute(
                    "SELECT COUNT(DISTINCT b.breakpoint_id) breakpoint_count,"
                    "COUNT(DISTINCT i.isoform_id) isoform_count FROM breakpoint b "
                    "LEFT JOIN isoform i ON i.breakpoint_id=b.breakpoint_id "
                    "WHERE b.gene_pair_id=? COLLATE NOCASE", (entity_id,),
                ).fetchone())
                normal_background = self.rows(db.execute(
                    "SELECT n.evidence_status,COUNT(*) isoform_count FROM isoform i "
                    "JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id "
                    "WHERE i.gene_pair_id=? COLLATE NOCASE GROUP BY n.evidence_status "
                    "ORDER BY isoform_count DESC", (entity_id,),
                ))

            edge_total = db.execute(
                "SELECT COUNT(*) FROM v_evidence_graph_edge WHERE "
                "(source_type=? AND source_id=? COLLATE NOCASE) OR "
                "(target_type=? AND target_id=? COLLATE NOCASE)",
                (entity_type, entity_id, entity_type, entity_id),
            ).fetchone()[0]
        return {
            "node": dict(node),
            "nodes": nodes,
            "edges": edges,
            "external_annotations": direct_annotations,
            "neighborhood_annotations": neighborhood_annotations,
            "evidence_summary": evidence_summary,
            "structural_summary": structural_summary,
            "normal_background": normal_background,
            "annotation_scope": {
                "status": annotation_status,
                "direct_annotation_count": len(direct_annotations),
                "returned_neighborhood_annotation_count": len(neighborhood_annotations),
                "database_annotation_count": database_annotation_count,
                "imported_source_count": imported_source_count,
            },
            "query_scope": {
                "max_depth": 2 if entity_type == "gene_pair" else 1,
                "edge_limit": limit,
                "returned_edge_count": len(edges),
                "returned_node_count": len(nodes),
                "center_one_hop_edge_count": edge_total,
                "truncated": len(edges) >= limit or edge_total > limit,
            },
        }, release

    def annotation_coverage(self) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.connect() as db:
            source_count = db.execute("SELECT COUNT(*) FROM annotation_source").fetchone()[0]
            annotation_count = db.execute("SELECT COUNT(*) FROM entity_annotation").fetchone()[0]
            by_type = self.rows(db.execute(
                "SELECT entity_type,annotation_type,evidence_level,COUNT(*) annotation_count "
                "FROM entity_annotation GROUP BY entity_type,annotation_type,evidence_level "
                "ORDER BY entity_type,annotation_type,evidence_level"
            ))
            sources = self.rows(db.execute(
                "SELECT source_id,source_name,source_version,source_url,source_license,retrieved_at,citation "
                "FROM annotation_source ORDER BY source_name,source_version"
            ))
            release = self.release(db)
        return {
            "source_count": source_count, "annotation_count": annotation_count,
            "coverage": by_type, "sources": sources,
            "domain_prediction_status": "NOT_IMPORTED" if not any(
                row["annotation_type"].lower().startswith("domain") for row in by_type
            ) else "IMPORTED",
        }, release

    def literature_gene_pairs(self, limit: int = 100) -> tuple[dict[str, Any], dict[str, Any]]:
        """List gene pairs represented by imported literature annotations."""
        limit = max(1, min(int(limit), 500))
        with self.connect() as db:
            rows = self.rows(db.execute(
                "SELECT g.gene_pair_id,g.fusion_name,g.left_gene,g.right_gene,"
                "COUNT(a.annotation_id) annotation_count,"
                "COUNT(DISTINCT a.source_record_id) source_record_count,"
                "SUM(CASE WHEN a.annotation_type='LITERATURE_CLAIM' THEN 1 ELSE 0 END) claim_count,"
                "SUM(CASE WHEN a.annotation_type='LITERATURE_MENTION' THEN 1 ELSE 0 END) mention_count "
                "FROM gene_pair g JOIN entity_annotation a "
                "ON a.entity_type='gene_pair' AND a.entity_id=g.gene_pair_id COLLATE NOCASE "
                "WHERE a.annotation_type IN ('LITERATURE_MENTION','LITERATURE_CLAIM') "
                "GROUP BY g.gene_pair_id,g.fusion_name,g.left_gene,g.right_gene "
                "ORDER BY source_record_count DESC,annotation_count DESC,g.gene_pair_id LIMIT ?",
                (limit,),
            ))
            total = db.execute(
                "SELECT COUNT(DISTINCT entity_id) FROM entity_annotation "
                "WHERE entity_type='gene_pair' AND annotation_type IN "
                "('LITERATURE_MENTION','LITERATURE_CLAIM')"
            ).fetchone()[0]
            release = self.release(db)
        return {
            "gene_pair_count": total,
            "gene_pairs": rows,
            "scope": {
                "annotation_types": ["LITERATURE_MENTION", "LITERATURE_CLAIM"],
                "returned": len(rows), "limit": limit, "truncated": total > len(rows),
                "counts_are_imported_records_not_independent_experiments": True,
            },
        }, release

    def literature_mentions(
        self, gene_pair_id: str, limit: int = 25
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Return bounded, provenance-rich literature mentions for one gene pair."""
        gene_pair_id = gene_pair_id.strip().replace("--", "|")
        limit = max(1, min(int(limit), 100))
        with self.connect() as db:
            pair = db.execute(
                "SELECT gene_pair_id,fusion_name,left_gene,right_gene FROM gene_pair "
                "WHERE gene_pair_id=? COLLATE NOCASE LIMIT 1", (gene_pair_id,),
            ).fetchone()
            release = self.release(db)
            if pair is None:
                return None, release
            total = db.execute(
                "SELECT COUNT(*) FROM entity_annotation WHERE entity_type='gene_pair' "
                "AND entity_id=? COLLATE NOCASE AND annotation_type='LITERATURE_MENTION'",
                (pair["gene_pair_id"],),
            ).fetchone()[0]
            article_count = db.execute(
                "SELECT COUNT(DISTINCT source_record_id) FROM entity_annotation "
                "WHERE entity_type='gene_pair' AND entity_id=? COLLATE NOCASE "
                "AND annotation_type='LITERATURE_MENTION'",
                (pair["gene_pair_id"],),
            ).fetchone()[0]
            rows = self.rows(db.execute(
                "SELECT a.annotation_value,a.evidence_level,a.source_record_id,"
                "s.source_id,s.source_name,s.source_version,s.source_url,s.source_license,s.retrieved_at "
                "FROM entity_annotation a JOIN annotation_source s ON s.source_id=a.source_id "
                "WHERE a.entity_type='gene_pair' AND a.entity_id=? COLLATE NOCASE "
                "AND a.annotation_type='LITERATURE_MENTION' "
                "ORDER BY a.source_record_id,a.annotation_id LIMIT ?",
                (pair["gene_pair_id"], limit),
            ))
        mentions = []
        for row in rows:
            try:
                evidence = json.loads(row.pop("annotation_value"))
            except (TypeError, json.JSONDecodeError):
                evidence = {"raw_annotation_value": row.pop("annotation_value", None)}
            mentions.append({**evidence, **row})
        return {
            "gene_pair": dict(pair), "mention_count": total,
            "distinct_source_record_count": article_count, "mentions": mentions,
            "scope": {
                "annotation_type": "LITERATURE_MENTION",
                "human_review_required": True,
                "returned": len(mentions), "limit": limit, "truncated": total > len(mentions),
            },
        }, release

    @staticmethod
    def _claim_from_mention(mention: dict[str, Any]) -> dict[str, Any]:
        """Normalize legacy LITERATURE_MENTION JSON into a conservative claim view."""
        sentence = str(mention.get("sentence") or "")
        lower = sentence.lower()
        flags = {item for item in str(mention.get("automatic_flags") or "").split("|") if item}
        polarity = "NEGATED" if any(token in lower for token in (
            " no ", " not ", "without ", "negative for", "failed to detect", "absence of",
        )) else "AFFIRMED"
        certainty = "UNCERTAIN" if any(token in lower for token in (
            " may ", " might ", " could ", "possibly", "suggest", "potential", "putative",
        )) else "HIGH"
        functional = any(token in lower for token in (
            "knockdown", "knockout", "overexpress", "silenc", "rescue", "proliferation",
            "migration", "invasion", "colony formation", "tumor growth", "tumour growth",
        ))
        clinical = any(token in lower for token in (
            "response", "resistan", "sensitive", "inhibitor", "treatment", "therapy", "survival", "prognos",
        ))
        computational = any(token in lower for token in (
            "predicted", "in silico", "algorithm", "bioinformatic", "computational",
        ))
        detected = any(token in lower for token in (
            "detected", "confirmed", "identified", "harbor", "harbour", "positive", "presence of",
        ))
        if functional:
            evidence_type = "FUNCTIONAL_ASSAY"
        elif clinical:
            evidence_type = "CLINICAL_ASSOCIATION"
        elif computational:
            evidence_type = "COMPUTATIONAL_PREDICTION"
        elif detected:
            evidence_type = "SAMPLE_DETECTION"
        else:
            evidence_type = "LITERATURE_MENTION"
        if "METHOD_OR_DIAGNOSTIC" in flags or any(token in lower for token in ("pcr", "sequencing", "molecular testing", " fish ")):
            discourse_role = "METHOD"
        elif any(token in lower for token in ("has been reported", "previously", "known as", "is a ")):
            discourse_role = "BACKGROUND"
        else:
            discourse_role = "AUTHOR_RESULT"
        return {
            **mention,
            "claim": {
                "predicate": {
                    "FUNCTIONAL_ASSAY": "ASSOCIATED_WITH_FUNCTION",
                    "CLINICAL_ASSOCIATION": "ASSOCIATED_WITH_CLINICAL_CONTEXT",
                    "COMPUTATIONAL_PREDICTION": "PREDICTED_IN",
                    "SAMPLE_DETECTION": "DETECTED_IN",
                    "LITERATURE_MENTION": "MENTIONED_IN",
                }[evidence_type],
                "polarity": polarity,
                "certainty": certainty,
                "discourse_role": discourse_role,
                "evidence_type": evidence_type,
                "review_status": mention.get("review_decision") or "UNREVIEWED",
                "classification_source": "legacy-mention-conservative-view-1.0.0",
            },
        }

    def literature_claims(
        self,
        gene_pair_id: str,
        evidence_types: list[str] | None = None,
        polarity: str | None = None,
        limit: int = 25,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Return typed claim candidates while preserving each source mention."""
        result, release = self.literature_mentions(gene_pair_id, 100)
        if result is None:
            return None, release
        allowed_types = set(evidence_types or [])
        curated = []
        with self.connect() as db:
            rows = self.rows(db.execute(
                "SELECT a.annotation_value,a.evidence_level,a.source_record_id,"
                "s.source_id,s.source_name,s.source_version,s.source_url,s.source_license,s.retrieved_at "
                "FROM entity_annotation a JOIN annotation_source s ON s.source_id=a.source_id "
                "WHERE a.entity_type='gene_pair' AND a.entity_id=? COLLATE NOCASE "
                "AND a.annotation_type='LITERATURE_CLAIM' ORDER BY a.source_record_id,a.annotation_id LIMIT 100",
                (result["gene_pair"]["gene_pair_id"],),
            ))
        for row in rows:
            raw = row.pop("annotation_value", "")
            try:
                payload = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                payload = {"raw_annotation_value": raw}
            typed = {
                key: payload.get(key) for key in (
                    "predicate", "polarity", "certainty", "discourse_role", "evidence_type", "review_status",
                )
            }
            typed["classification_source"] = "reviewed-literature-claim"
            curated.append({
                **payload, **row, "sentence": payload.get("evidence_sentence", ""), "claim": typed,
            })
        candidates = curated or [self._claim_from_mention(mention) for mention in result["mentions"]]
        claims = []
        for claim in candidates:
            typed = claim["claim"]
            if allowed_types and typed["evidence_type"] not in allowed_types:
                continue
            if polarity and typed["polarity"] != polarity:
                continue
            claims.append(claim)
        by_type: dict[str, int] = {}
        by_role: dict[str, int] = {}
        for item in claims:
            typed = item["claim"]
            by_type[typed["evidence_type"]] = by_type.get(typed["evidence_type"], 0) + 1
            by_role[typed["discourse_role"]] = by_role.get(typed["discourse_role"], 0) + 1
        limit = max(1, min(int(limit), 100))
        return {
            "gene_pair": result["gene_pair"],
            "candidate_count": len(claims),
            "counts_by_evidence_type": by_type,
            "counts_by_discourse_role": by_role,
            "claims": claims[:limit],
            "scope": {
                "returned": min(len(claims), limit), "limit": limit,
                "truncated": len(claims) > limit,
                "classification_status": "CANDIDATE_REQUIRES_REVIEW",
            },
        }, release

    def gene_pair_evidence_brief(
        self, gene_pair_id: str, claim_limit: int = 25
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        atlas, release = self.gene_pair_research_brief(gene_pair_id)
        if atlas is None:
            return None, release
        claims, _ = self.literature_claims(gene_pair_id, limit=claim_limit)
        return {
            "identity": atlas.get("identity", {}),
            "atlas": atlas,
            "literature": claims or {
                "candidate_count": 0, "counts_by_evidence_type": {},
                "counts_by_discourse_role": {}, "claims": [],
            },
            "synthesis_contract": {
                "separate_observation_from_claim": True,
                "report_conflicts": True,
                "require_source_sentence": True,
                "candidate_claims_require_review": True,
            },
        }, release

    def literature_understanding(
        self, gene_pair_id: str, limit: int = 50
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Organize source-grounded claims for interpretation without inventing conclusions."""
        result, release = self.literature_claims(gene_pair_id, limit=limit)
        if result is None:
            return None, release
        claims = result.get("claims", [])
        groups: dict[str, list[dict[str, Any]]] = {}
        reviewed = paragraph_linked = sentence_only = functional_ready = 0
        sources: set[str] = set()
        for item in claims:
            typed = item.get("claim", {})
            evidence_type = typed.get("evidence_type") or "UNCLASSIFIED"
            groups.setdefault(evidence_type, []).append(item)
            source = item.get("doi") or item.get("pmid") or item.get("source_record_id")
            if source:
                sources.add(str(source))
            status = str(typed.get("review_status") or item.get("review_status") or "").upper()
            if status in {"HUMAN_ACCEPT", "CURATED", "ACCEPTED"}:
                reviewed += 1
            quality = item.get("context_quality")
            paragraph = item.get("evidence_paragraph")
            if quality == "PARAGRAPH_LINKED" or paragraph:
                paragraph_linked += 1
            else:
                sentence_only += 1
            if (
                evidence_type == "FUNCTIONAL_ASSAY"
                and status in {"HUMAN_ACCEPT", "CURATED", "ACCEPTED"}
                and (quality == "PARAGRAPH_LINKED" or paragraph)
                and item.get("study_design") and item.get("outcome")
            ):
                functional_ready += 1
        affirmed = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "AFFIRMED")
        negated = sum(1 for item in claims if item.get("claim", {}).get("polarity") == "NEGATED")
        uncertain = sum(1 for item in claims if item.get("claim", {}).get("certainty") == "UNCERTAIN")
        if affirmed and negated:
            consistency = "MIXED_SURFACE_DIRECTIONS_REQUIRES_CONTEXT_REVIEW"
        elif affirmed:
            consistency = "NO_DIRECT_NEGATION_IN_RETURNED_CANDIDATES"
        else:
            consistency = "INSUFFICIENT_TO_ASSESS"
        studies_by_source: dict[str, dict[str, Any]] = {}
        for item in claims:
            source = str(item.get("doi") or item.get("pmid") or item.get("source_record_id") or "unknown")
            study = studies_by_source.setdefault(source, {
                "source_record_id": source,
                "doi": item.get("doi"), "pmid": item.get("pmid"), "title": item.get("title"),
                "evidence_types": [], "discourse_roles": [], "claim_count": 0,
                "affirmed_claims": 0, "negated_claims": 0, "uncertain_claims": 0,
                "has_paragraph_context": False, "has_human_accepted_claim": False,
                "representative_claims": [],
            })
            typed = item.get("claim", {})
            for field, value in (("evidence_types", typed.get("evidence_type")), ("discourse_roles", typed.get("discourse_role"))):
                if value and value not in study[field]:
                    study[field].append(value)
            study["claim_count"] += 1
            study["affirmed_claims"] += int(typed.get("polarity") == "AFFIRMED")
            study["negated_claims"] += int(typed.get("polarity") == "NEGATED")
            study["uncertain_claims"] += int(typed.get("certainty") == "UNCERTAIN")
            study["has_paragraph_context"] = study["has_paragraph_context"] or bool(
                item.get("evidence_paragraph") or item.get("context_quality") == "PARAGRAPH_LINKED"
            )
            status = str(typed.get("review_status") or item.get("review_status") or "").upper()
            study["has_human_accepted_claim"] = study["has_human_accepted_claim"] or status in {
                "HUMAN_ACCEPT", "CURATED", "ACCEPTED",
            }
            if len(study["representative_claims"]) < 3:
                study["representative_claims"].append(item)
        studies = list(studies_by_source.values())
        mixed_studies = sum(1 for study in studies if study["affirmed_claims"] and study["negated_claims"])
        return {
            **result,
            "evidence_groups": {
                key: {"count": len(values), "representative_claims": values[:3]}
                for key, values in groups.items()
            },
            "studies": studies,
            "study_summary": {
                "independent_study_count": len(studies),
                "studies_with_paragraph_context": sum(1 for study in studies if study["has_paragraph_context"]),
                "studies_with_human_accepted_claims": sum(1 for study in studies if study["has_human_accepted_claim"]),
                "studies_with_mixed_claim_directions": mixed_studies,
                "claim_count_is_not_study_count": True,
            },
            "interpretation_readiness": {
                "returned_sources": len(sources),
                "reviewed_claims": reviewed,
                "paragraph_linked_claims": paragraph_linked,
                "sentence_only_claims": sentence_only,
                "reviewed_functional_claims_with_context": functional_ready,
                "can_summarize_mentions_and_detection": bool(claims),
                "can_assess_function_or_mechanism": functional_ready > 0,
                "limitation": (
                    "Mechanism assessment requires a human-accepted functional claim with paragraph, study design and outcome."
                    if functional_ready == 0 else
                    "At least one reviewed contextual functional claim is available; conclusions remain limited to returned sources."
                ),
            },
            "consistency_assessment": {
                "status": consistency,
                "affirmed_candidates": affirmed,
                "negated_candidates": negated,
                "uncertain_candidates": uncertain,
                "is_claim_level_not_study_level": True,
            },
        }, release

    def semantic_aggregate(
        self,
        entity_level: str,
        group_by: list[str],
        metrics: list[str],
        filters: dict[str, str | int | float],
        limit: int = 20,
        per_group_limit: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Execute a small declarative analytics DSL without accepting SQL."""
        specs = {
            "gene_pair": ("gene_pair_sample_call", "gene_pair", "gene_pair_id"),
            "breakpoint": ("breakpoint_sample_call", "breakpoint", "breakpoint_id"),
            "isoform": ("isoform_sample_call", "isoform", "isoform_id"),
        }
        call_sample_indexes = {
            "gene_pair": "idx_gp_call_sample",
            "breakpoint": "idx_bp_call_sample",
            "isoform": "idx_iso_call_sample",
        }
        if entity_level not in specs:
            raise ValueError("Unsupported semantic entity level")
        calls, entity_table, identifier = specs[entity_level]
        call_sample_index = call_sample_indexes[entity_level]
        dimensions = {
            "entity_id": f"c.{identifier}",
            "cancer": "s.cancer", "cell_line": "s.cell_line", "project": "s.project",
            "platform": "s.platform", "cohort": "s.cohort",
        }
        if entity_level == "isoform":
            dimensions["splice_type"] = "e.splice_type"
        metric_sql = {
            "count_entities": f"COUNT(DISTINCT c.{identifier})",
            "count_samples": "COUNT(DISTINCT c.sample_id)",
            "count_cell_lines": "COUNT(DISTINCT CASE WHEN COALESCE(s.cell_line,'')<>'' THEN s.cell_line END)",
            "sum_supporting_reads": "COALESCE(SUM(c.sample_support_reads),0)",
            "mean_reconstructed_ffpm": "ROUND(AVG(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads*1000000.0/s.mapped_reads END),6)",
        }
        # The public semantic catalog uses domain names.  Legacy metric names
        # remain accepted by this repository route for backwards compatibility.
        normalized_metrics = [METRICS.get(metric, {}).get("legacy", metric) for metric in metrics]
        if not metrics or any(metric not in metric_sql for metric in normalized_metrics):
            raise ValueError("Unsupported or empty semantic metric list")
        if len(group_by) > 2 or any(item not in dimensions for item in group_by):
            raise ValueError("Unsupported semantic grouping")
        allowed_filters = {"cancer", "cell_line", "project", "platform", "cohort", "splice_type"}
        if set(filters) - allowed_filters:
            raise ValueError("Unsupported semantic filter")
        clauses = []
        parameters: list[Any] = []
        for key, value in filters.items():
            if key not in dimensions:
                raise ValueError("Filter is unavailable for this entity level")
            if key == "cell_line":
                # Apply the same identifier normalization used by the cell-line
                # profile and comparison endpoints to every semantic aggregate.
                clauses.append(f"{CELL_LINE_NORMALIZED_SQL} = ?")
                parameters.append(_normalized_cell_line(value))
            else:
                clauses.append(f"{dimensions[key]} = ? COLLATE NOCASE")
                parameters.append(value)
        dimension_select = [f"{dimensions[item]} AS {item}" for item in group_by]
        # Multiple catalog metrics can intentionally share one primitive (for
        # example supporting_sample_count and the conservative
        # cross_sample_reproducibility signal).  Ask SQLite to calculate the
        # DISTINCT aggregate once, then mirror the result into the requested
        # aliases below.  This matters on the deployed cold read-only volume.
        selected_metrics: list[tuple[str, str]] = []
        duplicate_metric_aliases: dict[str, str] = {}
        first_alias_for_legacy: dict[str, str] = {}
        for metric, legacy in zip(metrics, normalized_metrics):
            first_alias = first_alias_for_legacy.get(legacy)
            if first_alias is None:
                first_alias_for_legacy[legacy] = metric
                selected_metrics.append((metric, legacy))
            else:
                duplicate_metric_aliases[metric] = first_alias
        metric_select = [f"{metric_sql[legacy]} AS {metric}" for metric, legacy in selected_metrics]
        select = ",".join([*dimension_select, *metric_select])
        where = " AND ".join(clauses) if clauses else "1=1"
        grouping = " GROUP BY " + ",".join(dimensions[item] for item in group_by) if group_by else ""
        order_metric = metrics[0]
        limit = max(1, min(int(limit), 100))
        # Entity-table access is needed only for isoform splice_type.  All
        # initial catalog counts are defined from call identifiers and sample
        # observations, so an unconditional entity join merely causes remote
        # random reads without changing the result.
        needs_entity_join = "splice_type" in group_by or "splice_type" in filters
        entity_join = f" JOIN {entity_table} e ON e.{identifier}=c.{identifier}" if needs_entity_join else ""
        # There are few samples but many call rows.  Starting with ``sample``
        # and using the reviewed call-table sample index avoids a full remote
        # call-table scan followed by random sample lookups.  CROSS JOIN
        # deliberately fixes this join order in SQLite; it is equivalent to
        # the inner join here because the ON condition remains explicit.
        sample_first_from = (
            f"sample AS s CROSS JOIN {calls} AS c INDEXED BY {call_sample_index} "
            "ON c.sample_id=s.sample_id"
        )
        aggregate_query = f"SELECT {select} FROM {sample_first_from}{entity_join} WHERE {where}{grouping}"
        if per_group_limit is None:
            query = f"{aggregate_query} ORDER BY {order_metric} DESC LIMIT ?"
            query_parameters = [*parameters, limit]
            with self.semantic_connect() as db:
                rows = self.rows(db.execute(query, query_parameters))
                release = self.release(db)
        else:
            per_group_limit = max(1, min(int(per_group_limit), 20))
            partition_dimensions = [item for item in group_by if item != "entity_id"]
            if not partition_dimensions or "entity_id" not in group_by:
                raise ValueError("per_group_limit requires entity_id and another grouping dimension")
            # SQLite's GROUP BY plus window-function plan creates temporary
            # B-trees across the full call table.  On the deployed network
            # volume that can exceed the bounded request budget even though a
            # cancer-scoped call table is small.  For the common, catalogued
            # shape ``[one sample dimension, entity_id]`` stream the compact
            # call rows once and calculate the reviewed aggregate in memory.
            # This remains read-only and uses exactly the same distinct-sample
            # definitions as the SQL path, while avoiding a remote temp sort.
            can_stream_rank = len(partition_dimensions) == 1 and not needs_entity_join
            if can_stream_rank:
                partition_dimension = partition_dimensions[0]
                stream_query = (
                    f"SELECT {dimensions[partition_dimension]} AS _semantic_group,"
                    f"c.{identifier} AS entity_id,c.sample_id AS _sample_id,"
                    "c.sample_support_reads AS _support_reads,s.cell_line AS _cell_line,"
                    "s.mapped_reads AS _mapped_reads "
                    f"FROM {sample_first_from} "
                    f"WHERE {where}"
                )
                states: dict[tuple[Any, str], dict[str, Any]] = {}
                with self.semantic_connect() as db:
                    for call in db.execute(stream_query, parameters):
                        group_value = call["_semantic_group"]
                        entity_value = str(call["entity_id"])
                        state = states.setdefault((group_value, entity_value), {
                            "samples": set(), "cell_lines": set(), "support_reads": 0,
                            "ffpm_total": 0.0, "ffpm_count": 0,
                        })
                        state["samples"].add(call["_sample_id"])
                        cell_line = str(call["_cell_line"] or "").strip()
                        if cell_line:
                            state["cell_lines"].add(cell_line)
                        reads = call["_support_reads"] or 0
                        state["support_reads"] += reads
                        mapped_reads = call["_mapped_reads"] or 0
                        if mapped_reads > 0:
                            state["ffpm_total"] += reads * 1000000.0 / mapped_reads
                            state["ffpm_count"] += 1
                    release = self.release(db)

                ranked: dict[Any, list[dict[str, Any]]] = defaultdict(list)
                for (group_value, entity_value), state in states.items():
                    row: dict[str, Any] = {
                        partition_dimension: group_value,
                        "entity_id": entity_value,
                    }
                    for metric, legacy in selected_metrics:
                        if legacy == "count_entities":
                            row[metric] = 1
                        elif legacy == "count_samples":
                            row[metric] = len(state["samples"])
                        elif legacy == "count_cell_lines":
                            row[metric] = len(state["cell_lines"])
                        elif legacy == "sum_supporting_reads":
                            row[metric] = state["support_reads"]
                        elif legacy == "mean_reconstructed_ffpm":
                            row[metric] = (
                                round(state["ffpm_total"] / state["ffpm_count"], 6)
                                if state["ffpm_count"] else None
                            )
                    ranked[group_value].append(row)
                rows = []
                for group_value in sorted(ranked, key=lambda value: "" if value is None else str(value)):
                    ranked[group_value].sort(
                        key=lambda row: (-(row.get(order_metric) or 0), str(row["entity_id"]))
                    )
                    rows.extend(ranked[group_value][:per_group_limit])
                rows = rows[:limit]
            else:
                partition_by = ",".join(partition_dimensions)
                grouped_order = f"{order_metric} DESC,entity_id ASC"
                query = (
                    f"WITH grouped AS ({aggregate_query}), ranked AS ("
                    f"SELECT grouped.*,ROW_NUMBER() OVER (PARTITION BY {partition_by} ORDER BY {grouped_order}) AS _semantic_rank FROM grouped"
                    f") SELECT * FROM ranked WHERE _semantic_rank<=? ORDER BY {partition_by},{grouped_order} LIMIT ?"
                )
                query_parameters = [*parameters, per_group_limit, limit]
                with self.semantic_connect() as db:
                    rows = self.rows(db.execute(query, query_parameters))
                    release = self.release(db)
        for row in rows:
            row.pop("_semantic_rank", None)
            for alias, source_alias in duplicate_metric_aliases.items():
                row[alias] = row[source_alias]
        return {
            "rows": rows,
            "query_plan": {
                "entity_level": entity_level, "group_by": group_by,
                "metrics": metrics, "filters": filters, "limit": limit, "per_group_limit": per_group_limit,
                "ordering": {"metric": order_metric, "direction": "descending"},
            },
        }, release

    def rank_cell_line_isoforms(
        self, cell_line: str, metric: str = "pooled_ffpm", limit: int = 10
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        cell_line = cell_line.strip()
        if not cell_line:
            raise ValueError("A cell-line name is required")
        metrics = {
            "pooled_ffpm": "pooled_reconstructed_ffpm",
            "mean_ffpm": "mean_reconstructed_ffpm",
            "max_ffpm": "max_reconstructed_ffpm",
            "supporting_reads": "supporting_reads",
        }
        if metric not in metrics:
            raise ValueError("Unsupported cell-line isoform ranking metric")
        limit = max(1, min(int(limit), MAX_PAGE_SIZE))
        order_column = metrics[metric]
        with self.connect() as db:
            rows = self.rows(db.execute(
                "SELECT i.isoform_id,i.gene_pair_id,i.fusion_name,i.left_gene,i.right_gene,"
                "i.splice_type,COUNT(DISTINCT c.sample_id) observed_sample_count,"
                "SUM(c.sample_support_reads) supporting_reads,"
                "SUM(CASE WHEN s.mapped_reads>0 THEN s.mapped_reads ELSE 0 END) mapped_reads_sum,"
                "ROUND(CASE WHEN SUM(CASE WHEN s.mapped_reads>0 THEN s.mapped_reads ELSE 0 END)>0 "
                "THEN SUM(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads ELSE 0 END)*1000000.0/"
                "SUM(CASE WHEN s.mapped_reads>0 THEN s.mapped_reads ELSE 0 END) END,6) pooled_reconstructed_ffpm,"
                "ROUND(AVG(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads*1000000.0/s.mapped_reads END),6) mean_reconstructed_ffpm,"
                "ROUND(MAX(CASE WHEN s.mapped_reads>0 THEN c.sample_support_reads*1000000.0/s.mapped_reads END),6) max_reconstructed_ffpm,"
                "'RECONSTRUCTED_FFPM' ffpm_type "
                "FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN isoform i ON i.isoform_id=c.isoform_id "
                "WHERE s.cohort='Cancer' AND (s.cell_line=? COLLATE NOCASE OR "
                "LOWER(REPLACE(REPLACE(s.cell_line,'-',''),' ',''))="
                "LOWER(REPLACE(REPLACE(?,'-',''),' ',''))) "
                "GROUP BY i.isoform_id "
                "ORDER BY " + order_column + " DESC,observed_sample_count DESC,supporting_reads DESC,i.isoform_id LIMIT ?",
                (cell_line, cell_line, limit),
            ))
            release = self.release(db)
        return rows, release

    def splice_landscape(self, cancer: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
        condition = " AND s.cancer LIKE ?" if cancer.strip() else ""
        params: list[Any] = [f"%{cancer.strip()}%"] if cancer.strip() else []
        with self.connect() as db:
            rows = self.rows(db.execute(
                "SELECT i.splice_type,COUNT(DISTINCT i.isoform_id) isoform_count,"
                "COUNT(DISTINCT c.sample_id) cancer_sample_count,"
                "COUNT(DISTINCT s.cell_line) cancer_cell_line_count,"
                "SUM(c.sample_support_reads) supporting_reads "
                "FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "JOIN isoform i ON i.isoform_id=c.isoform_id WHERE s.cohort='Cancer'" + condition + " "
                "GROUP BY i.splice_type ORDER BY isoform_count DESC,i.splice_type",
                params,
            ))
            release = self.release(db)
        return rows, release

    def evidence_quality(self) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.connect() as db:
            result = {
                "cancer_samples": db.execute("SELECT COUNT(*) FROM sample WHERE cohort='Cancer'").fetchone()[0],
                "cancer_samples_with_mapped_reads": db.execute(
                    "SELECT COUNT(*) FROM sample WHERE cohort='Cancer' AND mapped_reads>0"
                ).fetchone()[0],
                "isoforms": db.execute("SELECT COUNT(*) FROM isoform").fetchone()[0],
                "isoforms_with_sequence": db.execute("SELECT COUNT(*) FROM isoform_sequence").fetchone()[0],
                "isoforms_with_normal_annotation": db.execute(
                    "SELECT COUNT(*) FROM isoform_normal_annotation"
                ).fetchone()[0],
                "exact_normal_isoforms": db.execute(
                    "SELECT COUNT(*) FROM isoform_normal_annotation WHERE normal_detected=1"
                ).fetchone()[0],
                "gene_pair_observations": db.execute("SELECT COUNT(*) FROM gene_pair_sample_call").fetchone()[0],
                "breakpoint_observations": db.execute("SELECT COUNT(*) FROM breakpoint_sample_call").fetchone()[0],
                "isoform_observations": db.execute("SELECT COUNT(*) FROM isoform_sample_call").fetchone()[0],
            }
            release = self.release(db)
        return result, release

    def evidence_summary(
        self, entity_level: str, entity_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        configuration = {
            "gene_pair": ("v_gene_pair_evidence_summary", "gene_pair_id"),
            "breakpoint": ("v_breakpoint_evidence_summary", "breakpoint_id"),
            "isoform": ("v_isoform_evidence_summary", "isoform_id"),
        }
        if entity_level not in configuration:
            raise ValueError("entity_level must be gene_pair, breakpoint, or isoform")
        value = entity_id.strip()
        if not value or len(value) > 12_000:
            raise ValueError("entity_id is empty or too long")
        view, identifier = configuration[entity_level]
        with self.connect() as db:
            row = db.execute(
                f"SELECT * FROM {view} WHERE {identifier}=?", (value,)
            ).fetchone()
            release = self.release(db)
        result = dict(row) if row else None
        if result:
            for field in (
                "max_reconstructed_ffpm", "mean_reconstructed_ffpm",
                "pooled_reconstructed_ffpm",
            ):
                if result.get(field) is not None:
                    result[field] = round(result[field], 6)
            result["tier_definition"] = {
                "OBSERVATIONAL_TIER_A": "Complete components and observations in at least two represented cancer labels.",
                "OBSERVATIONAL_TIER_B": "Complete components and recurrence across at least two represented cell lines or samples.",
                "OBSERVATIONAL_TIER_C": "Complete components in a single represented sample context.",
                "OBSERVATIONAL_LIMITED": "One or more required evidence components are incomplete.",
            }
        return result, release

    def gene_pair(self, gene_pair_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        with self.connect() as db:
            pair = db.execute("SELECT * FROM gene_pair WHERE gene_pair_id=?", (gene_pair_id,)).fetchone()
            if pair is None:
                matches = db.execute(
                    "SELECT * FROM gene_pair WHERE fusion_name=? COLLATE NOCASE LIMIT 2", (gene_pair_id,)
                ).fetchall()
                pair = matches[0] if len(matches) == 1 else None
            release = self.release(db)
            if pair is None:
                return None, release
            pair_id = pair["gene_pair_id"]
            breakpoints = self.rows(db.execute(
                "SELECT b.breakpoint_id,b.left_chromosome,b.left_position,b.left_strand,"
                "b.right_chromosome,b.right_position,b.right_strand,COUNT(i.isoform_id) isoform_count "
                "FROM breakpoint b LEFT JOIN isoform i ON i.breakpoint_id=b.breakpoint_id "
                "WHERE b.gene_pair_id=? GROUP BY b.breakpoint_id ORDER BY isoform_count DESC LIMIT 100",
                (pair_id,),
            ))
            observations = self.rows(db.execute(
                "SELECT s.sample_id,s.cell_line,s.cancer,c.sample_support_reads,s.mapped_reads,"
                "CASE WHEN s.mapped_reads>0 THEN ROUND(c.sample_support_reads*1000000.0/s.mapped_reads,6) "
                "ELSE NULL END ffpm,'RECONSTRUCTED_FFPM' ffpm_type "
                "FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "WHERE c.gene_pair_id=? ORDER BY c.sample_support_reads DESC LIMIT 100",
                (pair_id,),
            ))
        return {"gene_pair": dict(pair), "breakpoints": breakpoints, "observations": observations}, release

    def breakpoint(self, breakpoint_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM breakpoint WHERE breakpoint_id=?", (breakpoint_id,)).fetchone()
            release = self.release(db)
            if row is None:
                return None, release
            isoforms = self.rows(db.execute(
                "SELECT isoform_id,splice_type,internal_junction_chain FROM isoform "
                "WHERE breakpoint_id=? ORDER BY isoform_id LIMIT 100", (breakpoint_id,)
            ))
            observations = self.rows(db.execute(
                "SELECT s.sample_id,s.cell_line,s.cancer,c.sample_support_reads,s.mapped_reads,"
                "CASE WHEN s.mapped_reads>0 THEN ROUND(c.sample_support_reads*1000000.0/s.mapped_reads,6) "
                "ELSE NULL END ffpm,'RECONSTRUCTED_FFPM' ffpm_type,c.resolution_status "
                "FROM breakpoint_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "WHERE c.breakpoint_id=? ORDER BY c.sample_support_reads DESC LIMIT 100", (breakpoint_id,)
            ))
        return {"breakpoint": dict(row), "isoforms": isoforms, "observations": observations}, release

    def isoform(self, isoform_id: str, include_sequence: bool = False) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        sequence_column = ",so.sequence" if include_sequence else ""
        with self.connect() as db:
            row = db.execute(
                "SELECT i.*,b.left_chromosome,b.left_position,b.left_strand,b.right_chromosome,"
                "b.right_position,b.right_strand,x.sequence_id,x.sequence_type,x.sequence_class,"
                "x.sequence_source,so.sequence_length" + sequence_column + " "
                "FROM isoform i JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id "
                "LEFT JOIN isoform_sequence x ON x.isoform_id=i.isoform_id "
                "LEFT JOIN sequence_object so ON so.sequence_id=x.sequence_id WHERE i.isoform_id=?",
                (isoform_id,),
            ).fetchone()
            release = self.release(db)
            if row is None:
                return None, release
            observations = self.rows(db.execute(
                "SELECT s.sample_id,s.cell_line,s.cancer,s.project,s.platform,c.sample_support_reads,"
                "s.mapped_reads,CASE WHEN s.mapped_reads>0 "
                "THEN ROUND(c.sample_support_reads*1000000.0/s.mapped_reads,6) ELSE NULL END ffpm,"
                "'RECONSTRUCTED_FFPM' ffpm_type "
                "FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id "
                "WHERE c.isoform_id=? ORDER BY c.sample_support_reads DESC LIMIT 100", (isoform_id,)
            ))
        return {"isoform": dict(row), "observations": observations}, release

    def normal_evidence(self, isoform_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM v_isoform_normal_evidence WHERE isoform_id=?", (isoform_id,)
            ).fetchone()
            release = self.release(db)
            if row is None:
                return None, release
            matches = self.rows(db.execute(
                "SELECT normal_feature_id,left_breakpoint_offset_bp,right_breakpoint_offset_bp,"
                "chain_match_direction,chain_relation,chain_max_offset_bp,matched_junction_count,"
                "normal_support_reads FROM isoform_normal_match_evidence WHERE isoform_id=? "
                "ORDER BY normal_support_reads DESC LIMIT 100", (isoform_id,)
            ))
        return {"summary": dict(row), "matches": matches}, release

    def compare_isoforms(self, ids: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        clean_ids = list(dict.fromkeys(str(value).strip() for value in ids if str(value).strip()))
        if not clean_ids or len(clean_ids) > MAX_COMPARE_IDS:
            raise ValueError(f"Provide between 1 and {MAX_COMPARE_IDS} unique isoform IDs")
        placeholders = ",".join("?" for _ in clean_ids)
        with self.connect() as db:
            rows = self.rows(db.execute(
                f"SELECT i.isoform_id,i.fusion_name,i.breakpoint_id,i.splice_type,"
                f"i.internal_junction_chain,n.evidence_status,so.sequence_length,"
                f"COUNT(DISTINCT c.sample_id) cancer_observation_count,"
                f"COALESCE(SUM(c.sample_support_reads),0) supporting_reads "
                f"FROM isoform i LEFT JOIN v_isoform_normal_evidence n ON n.isoform_id=i.isoform_id "
                f"LEFT JOIN isoform_sequence x ON x.isoform_id=i.isoform_id "
                f"LEFT JOIN sequence_object so ON so.sequence_id=x.sequence_id "
                f"LEFT JOIN isoform_sample_call c ON c.isoform_id=i.isoform_id "
                f"WHERE i.isoform_id IN ({placeholders}) GROUP BY i.isoform_id ORDER BY i.isoform_id",
                clean_ids,
            ))
            release = self.release(db)
        return rows, release


METHODOLOGY = {
    "overview": "The atlas separates direction-preserving gene pairs, clustered breakpoints and splice-chain-defined isoforms.",
    "normal": "Normal evidence distinguishes exact isoform matches, related evidence, absence in tested data and untested entities; absence is not proof of cancer specificity.",
    "sequence": "Sequences are reference-guided exon-chain reconstructions; structural PASS is not experimental full-length validation.",
    "confidence": "High confidence describes detection and filtering evidence, not pathogenicity, oncogenicity or clinical actionability.",
    "ffpm": "RECONSTRUCTED_FFPM is calculated as support_reads times 1,000,000 divided by mapped_reads at the stated observation level. It is reconstructed fusion support, not TPM, FPKM, absolute expression, or cross-pipeline normalization.",
}
