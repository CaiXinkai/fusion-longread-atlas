"""Read-only, parameterized tools for the Fusion Atlas agent."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any


MAX_RESULTS = 25


class FusionTools:
    def __init__(self, database: str | Path):
        self.database = Path(database).resolve()
        if not self.database.is_file():
            raise FileNotFoundError(self.database)

    @contextmanager
    def _connect(self):
        # URI mode=ro prevents accidental writes even if a future query changes.
        connection = sqlite3.connect(f"file:{self.database.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    def overview(self) -> dict[str, Any]:
        with self._connect() as db:
            counts = {
                table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("sample", "gene_pair", "breakpoint", "isoform")
            }
            cancer_types = db.execute(
                "SELECT COUNT(DISTINCT cancer) FROM sample WHERE cohort='Cancer' AND cancer<>''"
            ).fetchone()[0]
            cell_lines = db.execute(
                "SELECT COUNT(DISTINCT cell_line) FROM sample WHERE cohort='Cancer' AND cell_line<>''"
            ).fetchone()[0]
            normal_isoforms = db.execute(
                "SELECT COUNT(*) FROM isoform_normal_annotation WHERE normal_detected=1"
            ).fetchone()[0]
            run = db.execute(
                "SELECT run_id, created_at, schema_version FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return {
            **counts,
            "cancer_types": cancer_types,
            "cancer_cell_lines": cell_lines,
            "normal_detected_isoforms": normal_isoforms,
            "database_run": dict(run) if run else None,
        }

    def search_fusions(
        self,
        query: str = "",
        cancer: str = "",
        min_cell_lines: int = 0,
        normal_detected: bool | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_RESULTS))
        query = query.strip()
        cancer = cancer.strip()
        params: list[Any] = []
        where = ["1=1"]
        if query:
            where.append("(g.fusion_name LIKE ? OR g.left_gene LIKE ? OR g.right_gene LIKE ? OR g.gene_pair_id LIKE ?)")
            token = f"%{query}%"
            params.extend([token] * 4)
        if cancer:
            where.append("EXISTS (SELECT 1 FROM gene_pair_sample_call gc JOIN sample s ON s.sample_id=gc.sample_id WHERE gc.gene_pair_id=g.gene_pair_id AND s.cancer LIKE ?)")
            params.append(f"%{cancer}%")
        normal_clause = ""
        if normal_detected is not None:
            normal_clause = "AND COALESCE(n.normal_isoform_count, 0) > 0" if normal_detected else "AND COALESCE(n.normal_isoform_count, 0) = 0"
        min_cell_lines = max(0, int(min_cell_lines))
        sql = f"""
            WITH structure AS (
                SELECT g.gene_pair_id,
                       COUNT(DISTINCT b.breakpoint_id) AS breakpoint_count,
                       COUNT(DISTINCT i.isoform_id) AS isoform_count
                FROM gene_pair g
                LEFT JOIN breakpoint b ON b.gene_pair_id=g.gene_pair_id
                LEFT JOIN isoform i ON i.gene_pair_id=g.gene_pair_id
                GROUP BY g.gene_pair_id
            ), observations AS (
                SELECT c.gene_pair_id,
                       COUNT(DISTINCT c.sample_id) AS cancer_sample_count,
                       COUNT(DISTINCT s.cell_line) AS cancer_cell_line_count,
                       SUM(c.sample_support_reads) AS supporting_reads
                FROM gene_pair_sample_call c
                JOIN sample s ON s.sample_id=c.sample_id AND s.cohort='Cancer'
                GROUP BY c.gene_pair_id
            ), normal AS (
                SELECT i.gene_pair_id,
                       COUNT(DISTINCT CASE WHEN n.normal_detected=1 THEN i.isoform_id END) AS normal_isoform_count,
                       COUNT(DISTINCT CASE WHEN n.normal_match_level <> 'NOT_DETECTED' THEN i.isoform_id END) AS normal_related_isoform_count
                FROM isoform i
                LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id
                GROUP BY i.gene_pair_id
            )
            SELECT g.gene_pair_id, g.fusion_name, g.left_gene, g.right_gene,
                   st.breakpoint_count, st.isoform_count,
                   COALESCE(o.cancer_sample_count, 0) AS cancer_sample_count,
                   COALESCE(o.cancer_cell_line_count, 0) AS cancer_cell_line_count,
                   COALESCE(o.supporting_reads, 0) AS supporting_reads,
                   COALESCE(n.normal_isoform_count, 0) AS normal_isoform_count,
                   COALESCE(n.normal_related_isoform_count, 0) AS normal_related_isoform_count,
                   CASE
                     WHEN COALESCE(n.normal_isoform_count, 0) > 0 THEN 'DETECTED_EXACT_ISOFORM'
                     WHEN COALESCE(n.normal_related_isoform_count, 0) > 0 THEN 'RELATED_EVIDENCE_ONLY'
                     ELSE 'NOT_DETECTED_IN_TESTED_NORMAL_DATA'
                   END AS normal_evidence_status
            FROM gene_pair g
            JOIN structure st ON st.gene_pair_id=g.gene_pair_id
            LEFT JOIN observations o ON o.gene_pair_id=g.gene_pair_id
            LEFT JOIN normal n ON n.gene_pair_id=g.gene_pair_id
            WHERE {' AND '.join(where)}
              AND COALESCE(o.cancer_cell_line_count, 0) >= ?
              {normal_clause}
            ORDER BY cancer_cell_line_count DESC, supporting_reads DESC, g.fusion_name
            LIMIT ?
        """
        params.extend([min_cell_lines, limit])
        with self._connect() as db:
            rows = self._rows(db.execute(sql, params))
        return rows

    def get_gene_pair(self, gene_pair_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            pair = db.execute(
                "SELECT * FROM gene_pair WHERE gene_pair_id=?", (gene_pair_id,)
            ).fetchone()
            if not pair:
                # Accept a human-readable fusion name when it resolves uniquely.
                matches = db.execute(
                    "SELECT * FROM gene_pair WHERE fusion_name=? COLLATE NOCASE LIMIT 2", (gene_pair_id,)
                ).fetchall()
                if len(matches) != 1:
                    return None
                pair = matches[0]
            pair_id = pair["gene_pair_id"]
            breakpoints = self._rows(db.execute(
                """SELECT b.breakpoint_id, b.left_chromosome, b.left_position,
                          b.right_chromosome, b.right_position,
                          COUNT(DISTINCT i.isoform_id) AS isoform_count
                   FROM breakpoint b LEFT JOIN isoform i ON i.breakpoint_id=b.breakpoint_id
                   WHERE b.gene_pair_id=? GROUP BY b.breakpoint_id
                   ORDER BY isoform_count DESC LIMIT 25""", (pair_id,)
            ))
            observations = self._rows(db.execute(
                """SELECT s.sample_id, s.cell_line, s.cancer, c.sample_support_reads
                   FROM gene_pair_sample_call c JOIN sample s ON s.sample_id=c.sample_id
                   WHERE c.gene_pair_id=? ORDER BY c.sample_support_reads DESC LIMIT 25""", (pair_id,)
            ))
            normal_count = db.execute(
                """SELECT COUNT(*) FROM isoform i JOIN isoform_normal_annotation n
                   ON n.isoform_id=i.isoform_id WHERE i.gene_pair_id=? AND n.normal_detected=1""",
                (pair_id,),
            ).fetchone()[0]
        return {
            "gene_pair": dict(pair),
            "breakpoints": breakpoints,
            "observations": observations,
            "normal_detected_isoform_count": normal_count,
        }

    def get_isoform(self, isoform_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """SELECT i.*, b.left_chromosome, b.left_position, b.left_strand,
                          b.right_chromosome, b.right_position, b.right_strand,
                          n.normal_detected, n.normal_match_level, n.normal_sample_count,
                          n.normal_cell_type_count, n.normal_total_support_reads,
                          x.sequence_type, x.sequence_class, so.sequence_length
                   FROM isoform i JOIN breakpoint b ON b.breakpoint_id=i.breakpoint_id
                   LEFT JOIN isoform_normal_annotation n ON n.isoform_id=i.isoform_id
                   LEFT JOIN isoform_sequence x ON x.isoform_id=i.isoform_id
                   LEFT JOIN sequence_object so ON so.sequence_id=x.sequence_id
                   WHERE i.isoform_id=?""", (isoform_id,)
            ).fetchone()
            if not row:
                return None
            observations = self._rows(db.execute(
                """SELECT s.sample_id, s.cell_line, s.cancer, c.sample_support_reads,
                          s.total_reads, s.mapped_reads
                   FROM isoform_sample_call c JOIN sample s ON s.sample_id=c.sample_id
                   WHERE c.isoform_id=? ORDER BY c.sample_support_reads DESC LIMIT 25""",
                (isoform_id,),
            ))
        return {"isoform": dict(row), "observations": observations}

    def compare_isoforms(self, isoform_ids: list[str]) -> list[dict[str, Any]]:
        result = []
        for isoform_id in isoform_ids[:10]:
            item = self.get_isoform(str(isoform_id))
            if item:
                row = item["isoform"]
                result.append({
                    "isoform_id": row["isoform_id"],
                    "fusion_name": row["fusion_name"],
                    "breakpoint_id": row["breakpoint_id"],
                    "splice_type": row["splice_type"],
                    "internal_junction_chain": row["internal_junction_chain"],
                    "normal_detected": row["normal_detected"],
                    "sequence_length": row["sequence_length"],
                    "cancer_observation_count": len(item["observations"]),
                    "supporting_reads": sum(x["sample_support_reads"] for x in item["observations"]),
                })
        return result

    @staticmethod
    def methodology(topic: str = "overview") -> dict[str, str]:
        entries = {
            "overview": "The atlas separates direction-preserving gene pairs, clustered breakpoints and splice-chain-defined isoforms. Biological entities are stored separately from sample observations.",
            "normal": "GTEx recurrent-fusion evidence is an external breakpoint-level annotation. Independently clustered long-read normal samples provide isoform-level matches. Absence from either source does not prove cancer specificity.",
            "sequence": "Displayed sequences are reference-guided exon-chain reconstructions supported by high-confidence long-read isoforms. Structural PASS does not prove that an RNA molecule is experimentally full length.",
            "confidence": "High confidence describes detection evidence and filtering, not oncogenicity, pathogenicity or clinical actionability.",
        }
        key = topic.lower().strip()
        return {"topic": key if key in entries else "overview", "text": entries.get(key, entries["overview"])}


def extract_fusion_term(question: str) -> str:
    """Extract common fusion notation without treating arbitrary text as SQL."""
    match = re.search(
        r"(?<![A-Za-z0-9])([A-Za-z0-9]+)\s*[-–—:/]\s*([A-Za-z0-9]+)(?![A-Za-z0-9])",
        question,
    )
    return f"{match.group(1)}--{match.group(2)}" if match else ""

