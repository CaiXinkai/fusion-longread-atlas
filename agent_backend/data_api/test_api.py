from __future__ import annotations

import os
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from data_api.app import create_app, explicit_fusion_events
from data_api.repository import ReadOnlyRepository


DATABASE = Path(os.getenv(
    "FUSION_TEST_DATABASE",
    str(Path(__file__).resolve().parents[2] / "analysis" / "database" / "fusion_longread_core.sqlite"),
)).expanduser()


class ReadOnlyDataApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repository = ReadOnlyRepository(
            DATABASE,
            query_timeout_seconds=float(os.getenv("DATA_API_QUERY_TIMEOUT", "30")),
        )
        cls.client = TestClient(create_app(cls.repository, internal_token="test-secret"))
        with cls.repository.connect() as db:
            cls.gene_pair_id = db.execute("SELECT gene_pair_id FROM gene_pair ORDER BY gene_pair_id LIMIT 1").fetchone()[0]
            cls.breakpoint_id = db.execute("SELECT breakpoint_id FROM breakpoint ORDER BY breakpoint_id LIMIT 1").fetchone()[0]
            cls.isoform_ids = [row[0] for row in db.execute("SELECT isoform_id FROM isoform ORDER BY isoform_id LIMIT 2")]

    def headers(self):
        return {"X-Internal-Token": "test-secret"}

    def test_literature_catalog_is_separate_from_atlas_and_preserves_profile_sources(self):
        class CatalogueRetriever:
            def literature_fusions(self, query, cancer, pathway, drug, limit, offset):
                self.filters = (query, cancer, pathway, drug, limit, offset)
                return {
                    "total": 1,
                    "fusions": [{
                        "gene_pair_id": "PTPRK|RSPO3", "fusion_name": "PTPRK--RSPO3",
                        "article_count": 1, "evidence_count": 2,
                        "cancers": ["small intestinal adenocarcinoma"],
                        "pathways": ["Wnt/beta-catenin"], "drugs": ["Wnt-targeted therapies"],
                    }],
                    "scope": {"limit": limit, "offset": offset, "returned": 1},
                }

            def literature_fusion_profile(self, gene_pair_id, **kwargs):
                self.profile_filters = kwargs
                if gene_pair_id != "PTPRK|RSPO3":
                    return None
                return {
                    "fusion": {"gene_pair_id": gene_pair_id, "fusion_name": "PTPRK--RSPO3"},
                    "summary": {"article_count": 1, "evidence_count": 2,
                                "cancers": ["small intestinal adenocarcinoma"],
                                "pathways": ["Wnt/beta-catenin"], "drugs": ["Wnt-targeted therapies"]},
                    "claims": [{"claim_id": "claim-1", "predicate": "ASSOCIATED_WITH_PATHWAY",
                                "object_text": "Wnt/beta-catenin", "doi_url": "https://doi.org/10.example/test"}],
                    "articles": [{"article_id": "pmid:1", "title": "Source article",
                                  "doi_url": "https://doi.org/10.example/test"}],
                }

        retriever = CatalogueRetriever()
        client = TestClient(create_app(self.repository, internal_token="test-secret", rag_retriever=retriever))
        listing = client.get(
            "/api/v1/literature-catalog/fusions?query=PTPRK&pathway=Wnt&limit=10",
            headers=self.headers(),
        )
        self.assertEqual(listing.status_code, 200)
        payload = listing.json()["data"]
        self.assertEqual(payload["fusions"][0]["gene_pair_id"], "PTPRK|RSPO3")
        self.assertNotIn("breakpoint", str(payload).lower())
        self.assertEqual(retriever.filters, ("PTPRK", "", "Wnt", "", 10, 0))
        profile = client.get("/api/v1/literature-catalog/fusions/PTPRK%7CRSPO3", headers=self.headers())
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.json()["data"]["articles"][0]["doi_url"], "https://doi.org/10.example/test")
        self.assertEqual(retriever.profile_filters["claim_limit"], 10)

    def test_literature_catalog_returns_an_empty_result_without_reporting_graph_failure(self):
        class EmptyCatalogueRetriever:
            def literature_fusions(self, query, cancer, pathway, drug, limit, offset):
                return {
                    "total": 0,
                    "fusions": [],
                    "scope": {"limit": limit, "offset": offset, "returned": 0},
                }

        client = TestClient(create_app(
            self.repository,
            internal_token="test-secret",
            rag_retriever=EmptyCatalogueRetriever(),
        ))
        response = client.get("/api/v1/literature-catalog/fusions", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["total"], 0)
        self.assertEqual(response.json()["data"]["fusions"], [])

    def test_health_does_not_disclose_database_path(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(str(DATABASE), response.text)

    def test_missing_semantic_cache_falls_back_to_core_database(self):
        repository = ReadOnlyRepository(
            DATABASE,
            semantic_database=DATABASE.parent / "missing-semantic-cache.sqlite",
        )
        self.assertEqual(repository.semantic_database, repository.database)
        self.assertEqual(repository.semantic_cache_metadata(), {
            "status": "missing", "source": "core_database",
        })

    def test_matching_local_core_snapshot_is_used_for_general_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.sqlite"
            local = Path(directory) / "local.sqlite"
            for path in (source, local):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(
                        "CREATE TABLE pipeline_run (run_id TEXT, created_at TEXT, "
                        "schema_version TEXT, source_fingerprint TEXT)"
                    )
                    db.execute("INSERT INTO pipeline_run VALUES ('same', '2026-01-01', '1', 'fingerprint')")
                    db.execute("CREATE TABLE marker (value TEXT)")
                    db.execute("INSERT INTO marker VALUES (?)", ("local" if path == local else "source",))
            repository = ReadOnlyRepository(source, local_database=local)
            with repository.connect() as db:
                self.assertEqual(db.execute("SELECT value FROM marker").fetchone()[0], "local")
            self.assertEqual(repository.local_core_cache_metadata(), {
                "status": "active", "source": "local_core_snapshot",
            })

    def test_stale_semantic_cache_falls_back_to_core_database(self):
        with tempfile.TemporaryDirectory() as directory:
            stale_cache = Path(directory) / "stale.sqlite"
            with closing(sqlite3.connect(stale_cache)) as db, db:
                db.execute(
                    "CREATE TABLE pipeline_run (run_id TEXT, created_at TEXT, "
                    "schema_version TEXT, source_fingerprint TEXT)"
                )
                db.execute(
                    "INSERT INTO pipeline_run VALUES ('other', '2020-01-01', '0', 'different')"
                )
            repository = ReadOnlyRepository(DATABASE, semantic_database=stale_cache)
        self.assertEqual(repository.semantic_database, repository.database)
        self.assertEqual(repository.semantic_cache_metadata(), {
            "status": "stale_or_invalid", "source": "core_database",
        })

    def test_vanished_semantic_cache_falls_back_on_next_aggregate_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "cache.sqlite"
            with closing(sqlite3.connect(cache)) as db, db:
                db.execute(
                    "CREATE TABLE pipeline_run (run_id TEXT, created_at TEXT, "
                    "schema_version TEXT, source_fingerprint TEXT)"
                )
                with closing(sqlite3.connect(DATABASE)) as core, core:
                    row = core.execute(
                        "SELECT run_id,created_at,schema_version,source_fingerprint "
                        "FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
                    ).fetchone()
                db.execute("INSERT INTO pipeline_run VALUES (?,?,?,?)", row)
            repository = ReadOnlyRepository(DATABASE, semantic_database=cache)
            cache.unlink()
            with repository.semantic_connect() as db:
                self.assertEqual(db.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(repository.semantic_cache_metadata(), {
            "status": "missing", "source": "core_database",
        })

    def test_protected_endpoint_requires_token(self):
        self.assertEqual(self.client.get("/api/v1/metadata").status_code, 401)

    def test_internal_nl2sql_is_double_validated_and_read_only(self):
        safe = {
            "sql": "SELECT fusion_name FROM gene_pair WHERE left_gene = ? LIMIT 2",
            "parameters": ["EML4"],
        }
        unsafe = {"sql": "SELECT input_fastq FROM sample", "parameters": []}
        with mock.patch.dict("os.environ", {"NL2SQL_ENABLED": "true"}):
            ok = self.client.post("/api/v1/internal/nl2sql", json=safe, headers=self.headers())
            denied = self.client.post("/api/v1/internal/nl2sql", json=unsafe, headers=self.headers())
        self.assertEqual(ok.status_code, 200)
        self.assertIn("rows", ok.json()["data"])
        self.assertEqual(denied.status_code, 422)
        self.assertNotIn("input_fastq", denied.text)

    def test_internal_nl2sql_is_disabled_by_default_and_requires_token(self):
        body = {"sql": "SELECT fusion_name FROM gene_pair LIMIT 1", "parameters": []}
        with mock.patch.dict("os.environ", {"NL2SQL_ENABLED": "false"}):
            self.assertEqual(self.client.post("/api/v1/internal/nl2sql", json=body, headers=self.headers()).status_code, 404)
        with mock.patch.dict("os.environ", {"NL2SQL_ENABLED": "true"}):
            self.assertEqual(self.client.post("/api/v1/internal/nl2sql", json=body).status_code, 401)

    def test_metadata_has_release_and_counts(self):
        response = self.client.get("/api/v1/metadata", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreater(payload["data"]["counts"]["isoform"], 0)
        self.assertEqual(payload["meta"]["data_release"]["schema_version"], "1.4.0")
        self.assertNotIn("source_directory", response.text)
        self.assertNotIn("metadata_path", response.text)

    def test_latest_daily_literature_event_uses_normalized_publication_date(self):
        with tempfile.TemporaryDirectory() as directory:
            daily_database = Path(directory) / "daily.sqlite"
            with closing(sqlite3.connect(daily_database)) as database, database:
                database.execute(
                    "CREATE TABLE daily_paper (pmid TEXT, doi TEXT, title TEXT, abstract TEXT, "
                    "journal TEXT, publication_date TEXT, relevance_status TEXT)"
                )
                database.executemany(
                    "INSERT INTO daily_paper VALUES (?,?,?,?,?,?,?)",
                    [
                        ("1", "10.1/old", "Older", "EML4--ALK was detected.", "Journal", "2026-Dec", "RELEVANT"),
                        ("2", "10.1/new", "Newest RT-PCR protocol", "EWSR1::FLI1 was detected.", "Journal", "2027", "RELEVANT"),
                    ],
                )
            client = TestClient(create_app(
                self.repository, internal_token="test-secret", daily_literature_database=daily_database,
            ))
            response = client.get("/api/v1/literature/latest-fusion-event", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        result = response.json()["data"]
        self.assertEqual(result["article"]["pmid"], "2")
        self.assertEqual(result["article"]["normalized_publication_date"], "2027-01-01")
        self.assertEqual(result["fusion_event"]["gene_pair_id"], "EWSR1|FLI1")
        self.assertIsInstance(result["atlas_collection"]["is_collected"], bool)

    def test_semantic_query_composes_counts_and_latest_event(self):
        with tempfile.TemporaryDirectory() as directory:
            daily_database = Path(directory) / "daily.sqlite"
            with closing(sqlite3.connect(daily_database)) as database, database:
                database.execute(
                    "CREATE TABLE daily_paper (pmid TEXT, doi TEXT, title TEXT, abstract TEXT, "
                    "journal TEXT, publication_date TEXT, relevance_status TEXT)"
                )
                database.execute(
                    "INSERT INTO daily_paper VALUES (?,?,?,?,?,?,?)",
                    ("2", "10.1/new", "Newest", "EWSR1::FLI1 was detected.",
                     "Journal", "2027", "RELEVANT"),
                )
            client = TestClient(create_app(
                self.repository, internal_token="test-secret", daily_literature_database=daily_database,
            ))
            response = client.post(
                "/api/v1/semantic-query", headers=self.headers(),
                json={"operations": ["atlas_counts", "latest_literature_fusion_event"]},
            )
        self.assertEqual(response.status_code, 200)
        result = response.json()["data"]
        self.assertGreater(result["atlas_counts"]["counts"]["gene_pair"], 0)
        self.assertEqual(
            result["latest_literature_fusion_event"]["fusion_event"]["gene_pair_id"],
            "EWSR1|FLI1",
        )

    def test_semantic_counts_use_deployed_public_snapshot_when_available(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "fusion-atlas.json"
            snapshot.write_text(
                '{"meta":{"runId":"snapshot-run","databaseSchema":"1.4.0"},'
                '"counts":{"samples":7,"genePairs":11,"breakpoints":13,"isoforms":17}}',
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"FUSION_ATLAS_PUBLIC_JSON": str(snapshot)}):
                client = TestClient(create_app(self.repository, internal_token="test-secret"))
                response = client.post(
                    "/api/v1/semantic-query", headers=self.headers(),
                    json={"operations": ["atlas_counts"]},
                )
        self.assertEqual(response.status_code, 200)
        result = response.json()["data"]["atlas_counts"]
        self.assertEqual(result["counts"], {
            "sample": 7, "gene_pair": 11, "breakpoint": 13, "isoform": 17,
        })
        self.assertEqual(result["source"], "public_atlas_snapshot")

    def test_literature_corpus_metrics_deduplicates_doi_and_filters_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            daily_database = Path(directory) / "daily.sqlite"
            with closing(sqlite3.connect(daily_database)) as database, database:
                database.execute("CREATE TABLE daily_paper (pmid TEXT, doi TEXT, title TEXT, abstract TEXT, journal TEXT, publication_date TEXT, relevance_status TEXT)")
                database.executemany("INSERT INTO daily_paper VALUES (?,?,?,?,?,?,?)", [
                    ("1", "10.1/example", "A", "", "J", "2026-01-01", "RELEVANT"),
                    ("2", "10.1/EXAMPLE", "A2", "", "J", "2026-01-15", "RELEVANT"),
                    ("3", None, "B", "", "J", "2026-02", "RELEVANT"),
                    ("4", "10.1/no", "No", "", "J", "2026-01-20", "EXCLUDED"),
                ])
            client = TestClient(create_app(self.repository, internal_token="test-secret", daily_literature_database=daily_database))
            response = client.get("/api/v1/literature/corpus-metrics?date_from=2026-01-01&date_to=2026-01-31", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["unique_paper_count"], 1)
        self.assertEqual(data["relevant_record_count"], 2)

    def test_literature_corpus_metrics_uses_one_canonical_date_for_ranges_and_years(self):
        with tempfile.TemporaryDirectory() as directory:
            daily_database = Path(directory) / "daily.sqlite"
            with closing(sqlite3.connect(daily_database)) as database, database:
                database.execute("CREATE TABLE daily_paper (pmid TEXT, doi TEXT, title TEXT, abstract TEXT, journal TEXT, publication_date TEXT, relevance_status TEXT)")
                database.executemany("INSERT INTO daily_paper VALUES (?,?,?,?,?,?,?)", [
                    ("1", "10.1/example", "A", "", "J", "2025-12-31", "RELEVANT"),
                    ("2", "10.1/EXAMPLE", "A again", "", "J", "2026-01-15", "RELEVANT"),
                    ("3", None, "B", "", "J", "2026", "RELEVANT"),
                ])
            client = TestClient(create_app(self.repository, internal_token="test-secret", daily_literature_database=daily_database))
            full = client.get("/api/v1/literature/corpus-metrics", headers=self.headers()).json()["data"]
            january = client.get("/api/v1/literature/corpus-metrics?date_from=2026-01-01&date_to=2026-01-31", headers=self.headers()).json()["data"]
        self.assertEqual(full["unique_paper_count"], 2)
        self.assertEqual(full["publication_year_counts"], [{"year": 2025, "paper_count": 1, "is_future": False}, {"year": 2026, "paper_count": 1, "is_future": False}])
        self.assertEqual(full["quality"]["papers_with_conflicting_publication_dates"], 1)
        self.assertEqual(january["unique_paper_count"], 1)
        self.assertEqual(january["relevant_record_count"], 1)
    def test_literature_corpus_metrics_rejects_reversed_dates(self):
        response = self.client.get("/api/v1/literature/corpus-metrics?date_from=2026-02-01&date_to=2026-01-01", headers=self.headers())
        self.assertEqual(response.status_code, 422)

    def test_semantic_query_lists_explicit_breast_cancer_fusion_events(self):
        with tempfile.TemporaryDirectory() as directory:
            daily_database = Path(directory) / "daily.sqlite"
            with closing(sqlite3.connect(daily_database)) as database, database:
                database.execute(
                    "CREATE TABLE daily_paper (pmid TEXT, doi TEXT, title TEXT, abstract TEXT, "
                    "journal TEXT, publication_date TEXT, relevance_status TEXT)"
                )
                database.execute(
                    "INSERT INTO daily_paper VALUES (?,?,?,?,?,?,?)",
                    ("7", "10.1/breast", "Breast cancer fusion profiling", "ETV6::NTRK3 in breast carcinoma.",
                     "Journal", "2025-03-01", "RELEVANT"),
                )
            client = TestClient(create_app(
                self.repository, internal_token="test-secret", daily_literature_database=daily_database,
            ))
            response = client.post(
                "/api/v1/semantic-query", headers=self.headers(),
                json={"operations": ["literature_breast_cancer_fusion_events"]},
            )
        self.assertEqual(response.status_code, 200)
        result = response.json()["data"]["literature_breast_cancer_fusion_events"]
        self.assertEqual(result["disease_scope"], "breast_cancer")
        self.assertEqual(result["fusion_events"][0]["gene_pair_id"], "ETV6|NTRK3")

    def test_disease_literature_extraction_rejects_hyphenated_non_fusion_terms(self):
        self.assertEqual(
            explicit_fusion_events(
                "A breast-cancer fusion panel included ETV6--NTRK3 fusion; "
                "MDA-MB-231 cells, SDS-PAGE, FLT3-ITD, HER2-BC, and BCR-ABLP210 "
                "were also mentioned."
            ),
            [("ETV6", "NTRK3")],
        )
        self.assertEqual(
            explicit_fusion_events("MDA-MB-231 and SDS-PAGE were used in breast cancer."),
            [],
        )
        self.assertEqual(
            explicit_fusion_events("Breast carcinoma with ETV6--NTRK3 fusion was profiled."),
            [("ETV6", "NTRK3")],
        )

    def test_semantic_query_rejects_unreviewed_operation(self):
        response = self.client.post(
            "/api/v1/semantic-query", headers=self.headers(),
            json={"operations": ["write_graph"]},
        )
        self.assertEqual(response.status_code, 422)

    def test_readiness_is_lightweight_and_defers_full_integrity_audit(self):
        response = self.client.get("/api/ready", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["integrity"], "deferred_to_offline_audit")

    def test_successful_readiness_is_cached(self):
        app = create_app(self.repository, internal_token="test-secret")
        client = TestClient(app)
        with mock.patch.object(
            self.repository, "readiness", wraps=self.repository.readiness
        ) as readiness:
            self.assertEqual(client.get("/api/ready", headers=self.headers()).status_code, 200)
            self.assertEqual(client.get("/api/ready", headers=self.headers()).status_code, 200)
        self.assertEqual(readiness.call_count, 1)

    def test_search_is_paginated(self):
        response = self.client.get("/api/v1/fusions?limit=2", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertLessEqual(len(payload["data"]), 2)
        self.assertEqual(payload["meta"]["pagination"]["limit"], 2)

    def test_search_filters_by_gene_function_type(self):
        response = self.client.get(
            "/api/v1/fusions?gene_type=KINASE&limit=5", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200)
        rows = response.json()["data"]
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(
            "KINASE" in ((row.get("left_gene_types") or "") + "," + (row.get("right_gene_types") or ""))
            for row in rows
        ))

    def test_search_rejects_unknown_gene_function_type(self):
        response = self.client.get(
            "/api/v1/fusions?gene_type=UNKNOWN", headers=self.headers()
        )
        self.assertEqual(response.status_code, 422)

    def test_search_rejects_unbounded_page(self):
        response = self.client.get("/api/v1/fusions?limit=101", headers=self.headers())
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")

    def test_isoform_ranking_uses_distinct_cancer_cell_lines(self):
        response = self.client.get(
            "/api/v1/rankings/isoforms?metric=cancer_cell_lines&limit=3",
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["data"]
        self.assertGreater(len(rows), 0)
        self.assertLessEqual(len(rows), 3)
        self.assertEqual(payload["meta"]["ranking"]["cohort"], "Cancer")
        counts = [row["cancer_cell_line_count"] for row in rows]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertIn("isoform_id", rows[0])

    def test_research_summary_endpoints_are_read_only_and_bounded(self):
        paths = (
            "/api/v1/rankings/entities?entity_level=gene_pair&metric=cancer_samples&limit=2",
            "/api/v1/landscape/cancers?limit=2",
            "/api/v1/genes/ALK/partners?limit=2",
            "/api/v1/cell-lines/K562/profile?limit=2",
            "/api/v1/landscape/splicing",
            "/api/v1/evidence/quality",
            "/api/v1/cell-lines/MCF7/isoforms/ranking?metric=pooled_ffpm&limit=2",
        )
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path, headers=self.headers())
                self.assertEqual(response.status_code, 200)
                self.assertIn("data", response.json())

    def test_cell_line_profile_includes_distinct_entity_counts(self):
        response = self.client.get("/api/v1/cell-lines/MCF7/profile?limit=2", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertIn("counts", data)
        self.assertGreater(data["counts"]["sample_count"], 0)
        self.assertGreater(data["counts"]["isoform_count"], 0)

    def test_entity_endpoints(self):
        pair = self.client.get(f"/api/v1/fusions/{self.gene_pair_id}", headers=self.headers())
        breakpoint = self.client.get(f"/api/v1/breakpoints/{self.breakpoint_id}", headers=self.headers())
        isoform = self.client.get(f"/api/v1/isoforms/{self.isoform_ids[0]}", headers=self.headers())
        self.assertEqual(pair.status_code, 200)
        self.assertEqual(breakpoint.status_code, 200)
        self.assertEqual(isoform.status_code, 200)
        self.assertNotIn('"sequence":', isoform.text)

    def test_literature_endpoint_is_bounded_and_semantically_limited(self):
        response = self.client.get(
            f"/api/v1/literature/{self.gene_pair_id}?limit=2", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertLessEqual(len(payload["data"]["mentions"]), 2)
        self.assertEqual(payload["data"]["scope"]["annotation_type"], "LITERATURE_MENTION")
        limits = " ".join(payload["meta"]["evidence_limits"])
        self.assertIn("not proof", limits)

    def test_literature_gene_pairs_lists_imported_corpus_coverage(self):
        response = self.client.get("/api/v1/literature-gene-pairs?limit=10", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertLessEqual(len(data["gene_pairs"]), 10)
        self.assertIn("gene_pair_count", data)
        self.assertTrue(data["scope"]["counts_are_imported_records_not_independent_experiments"])

    def test_typed_literature_claims_preserve_review_boundary(self):
        response = self.client.get(
            f"/api/v1/literature-claims/{self.gene_pair_id}?limit=2", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("counts_by_evidence_type", payload["data"])
        self.assertEqual(payload["data"]["scope"]["classification_status"], "CANDIDATE_REQUIRES_REVIEW")
        self.assertIn("require", " ".join(payload["meta"]["evidence_limits"]))

    def test_literature_understanding_reports_interpretation_readiness(self):
        response = self.client.get(
            f"/api/v1/literature-understanding/{self.gene_pair_id}?limit=2",
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertIn("evidence_groups", data)
        self.assertIn("interpretation_readiness", data)
        self.assertIn("can_assess_function_or_mechanism", data["interpretation_readiness"])
        self.assertIn("consistency_assessment", data)
        self.assertTrue(data["consistency_assessment"]["is_claim_level_not_study_level"])
        self.assertIn("studies", data)
        self.assertTrue(data["study_summary"]["claim_count_is_not_study_count"])

    def test_declarative_analytics_is_bounded_and_returns_plan(self):
        response = self.client.post(
            "/api/v1/analytics/aggregate", headers=self.headers(),
            json={
                "entity_level": "gene_pair", "group_by": ["cancer"],
                "metrics": ["count_entities"], "filters": {}, "limit": 3,
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertLessEqual(len(payload["data"]["rows"]), 3)
        self.assertEqual(payload["data"]["query_plan"]["group_by"], ["cancer"])
        self.assertEqual(payload["meta"]["execution"], "declarative_read_only_analytics")

    def test_declarative_analytics_rejects_unreviewed_dimension(self):
        response = self.client.post(
            "/api/v1/analytics/aggregate", headers=self.headers(),
            json={
                "entity_level": "gene_pair", "group_by": ["patient_name"],
                "metrics": ["count_entities"], "filters": {}, "limit": 3,
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_semantic_catalog_exposes_small_versioned_metric_menu(self):
        response = self.client.get("/api/v1/semantic-catalog", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("version", payload["data"])
        self.assertIn("supporting_sample_count", payload["data"]["metrics"])
        self.assertIn("cross_sample_reproducibility", payload["data"]["metrics"])
        self.assertIn("not a prevalence", payload["data"]["metrics"]["cross_sample_reproducibility"]["definition"])
        self.assertIn("compatibility_matrix", payload["data"])
        self.assertIn("isoform", payload["data"]["compatibility_matrix"])
        self.assertIn("denominator", payload["data"]["metrics"]["mean_reconstructed_ffpm"])

    def test_semantic_plan_validates_executes_and_audits_concrete_release(self):
        with tempfile.TemporaryDirectory() as directory:
            audit_path = Path(directory) / "semantic-audit.jsonl"
            body = {
                "data_release": "current",
                "question_hash": "hashed-question-only",
                "steps": [{
                    "id": "cancer-sample-counts", "source": "atlas", "operation": "aggregate",
                    "entity_level": "gene_pair", "group_by": ["cancer"],
                    "metrics": ["supporting_sample_count", "cross_sample_reproducibility"],
                    "filters": {"cohort": "Cancer"}, "limit": 3,
                }],
            }
            with mock.patch.dict("os.environ", {"SEMANTIC_QUERY_AUDIT_LOG": str(audit_path)}):
                response = self.client.post("/api/v1/semantic-plan", headers=self.headers(), json=body)
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["meta"]["execution"], "validated_semantic_plan")
            self.assertNotEqual(payload["meta"]["resolved_data_release"], "current")
            step = payload["data"]["steps"][0]
            self.assertIn("supporting_sample_count", step["metric_definitions"])
            self.assertIn("denominator", step["metric_semantics"]["supporting_sample_count"])
            self.assertLessEqual(len(step["rows"]), 3)
            audit = audit_path.read_text(encoding="utf-8")
            self.assertIn('"status": "completed"', audit)
            self.assertIn('"question_hash": "hashed-question-only"', audit)
            self.assertNotIn("raw user question", audit)

    def test_semantic_plan_normalizes_cell_line_filter(self):
        response = self.client.post(
            "/api/v1/semantic-plan", headers=self.headers(), json={
                "data_release": "current",
                "steps": [{
                    "id": "mcf7-pairs", "source": "atlas", "operation": "aggregate",
                    "entity_level": "gene_pair", "group_by": ["entity_id"],
                    "metrics": ["supporting_sample_count"],
                    "filters": {"cell_line": "MCF7"}, "limit": 5,
                }],
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["data"]["steps"][0]["rows"])

    def test_semantic_plan_returns_top_entity_within_each_cancer(self):
        response = self.client.post(
            "/api/v1/semantic-plan", headers=self.headers(), json={
                "data_release": "current",
                "question_hash": "top-entity-per-cancer-fixture",
                "steps": [{
                    "id": "top-pair-per-cancer", "source": "atlas", "operation": "aggregate",
                    "entity_level": "gene_pair", "group_by": ["cancer", "entity_id"],
                    "metrics": ["supporting_sample_count", "cross_sample_reproducibility"],
                    "filters": {"cohort": "Cancer"}, "per_group_limit": 1, "limit": 100,
                }],
            },
        )
        self.assertEqual(response.status_code, 200)
        rows = response.json()["data"]["steps"][0]["rows"]
        self.assertTrue(rows)
        self.assertTrue(all(row.get("entity_id") for row in rows))
        self.assertTrue(all(
            row["supporting_sample_count"] == row["cross_sample_reproducibility"]
            for row in rows
        ))

    def test_semantic_plan_binds_one_unique_reviewed_dimension_from_prior_step(self):
        response = self.client.post("/api/v1/semantic-plan", headers=self.headers(), json={
            "data_release": "current", "steps": [
                {"id": "selected-cancer", "source": "atlas", "operation": "aggregate", "entity_level": "gene_pair", "group_by": ["cancer"], "metrics": ["distinct_entities"], "filters": {"cancer": "LUAD"}, "limit": 2},
                {"id": "luad-pairs", "source": "atlas", "operation": "aggregate", "entity_level": "gene_pair", "group_by": ["entity_id"], "metrics": ["supporting_sample_count"], "filters": {}, "limit": 2, "depends_on": ["selected-cancer"], "input_bindings": [{"filter": "cancer", "from_step": "selected-cancer", "from_field": "cancer"}]},
            ],
        })
        self.assertEqual(response.status_code, 200)
        later = response.json()["data"]["steps"][1]
        self.assertEqual(later["resolved_input_bindings"][0]["value"], "LUAD")
        self.assertEqual(later["query_plan"]["filters"]["cancer"], "LUAD")

    def test_semantic_plan_rejects_undeclared_binding_dependency(self):
        response = self.client.post("/api/v1/semantic-plan", headers=self.headers(), json={
            "data_release": "current", "steps": [{
                "id": "bad-binding", "source": "atlas", "operation": "aggregate", "entity_level": "gene_pair", "group_by": [], "metrics": ["distinct_entities"], "filters": {}, "limit": 2,
                "input_bindings": [{"filter": "cancer", "from_step": "missing", "from_field": "cancer"}],
            }],
        })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "UNDECLARED_BINDING_DEPENDENCY")

    def test_semantic_plan_returns_machine_readable_compatibility_error(self):
        body = {
            "steps": [{
                "id": "bad-splice", "source": "atlas", "operation": "aggregate",
                "entity_level": "gene_pair", "group_by": ["splice_type"],
                "metrics": ["supporting_sample_count"], "filters": {}, "limit": 3,
            }],
        }
        response = self.client.post("/api/v1/semantic-plan", headers=self.headers(), json=body)
        self.assertEqual(response.status_code, 422)
        error = response.json()["error"]
        self.assertEqual(error["code"], "INVALID_METRIC_FILTER_COMBINATION")
        self.assertEqual(error["step_id"], "bad-splice")
        self.assertEqual(error["field"], "group_by")

    def test_analysis_sandbox_is_disabled_by_default_and_bounded_when_enabled(self):
        body = {
            "program": "values = [row.get('value', 0) for row in data]\nresult = {'total': sum(values)}",
            "data": [{"value": 2}, {"value": 3}],
        }
        self.assertEqual(
            self.client.post("/api/v1/internal/analyze", json=body, headers=self.headers()).status_code,
            404,
        )
        with mock.patch.dict("os.environ", {"ANALYSIS_SANDBOX_ENABLED": "true"}):
            response = self.client.post("/api/v1/internal/analyze", json=body, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["result"], {"total": 5})

    def test_analysis_sandbox_rejects_imports(self):
        body = {"program": "import os\nresult = os.listdir('.')", "data": []}
        with mock.patch.dict("os.environ", {"ANALYSIS_SANDBOX_ENABLED": "true"}):
            response = self.client.post("/api/v1/internal/analyze", json=body, headers=self.headers())
        self.assertEqual(response.status_code, 422)

    def test_transparent_evidence_summary_is_component_wise(self):
        response = self.client.get(
            f"/api/v1/evidence/isoform/{self.isoform_ids[0]}", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        data = payload["data"]
        self.assertIn(data["evidence_tier"], {
            "OBSERVATIONAL_TIER_A", "OBSERVATIONAL_TIER_B",
            "OBSERVATIONAL_TIER_C", "OBSERVATIONAL_LIMITED",
        })
        for field in (
            "cancer_sample_count", "cancer_cell_line_count", "cancer_type_count",
            "total_support_reads", "ffpm_evaluable_count", "observational_breadth",
            "evidence_completeness", "normal_evidence_status", "tier_definition",
        ):
            self.assertIn(field, data)
        self.assertIn("not a pathogenicity", " ".join(payload["meta"]["evidence_limits"]))

    def test_evidence_summary_rejects_unknown_level(self):
        response = self.client.get(
            "/api/v1/evidence/unknown/value", headers=self.headers()
        )
        self.assertEqual(response.status_code, 422)

    def test_all_observation_levels_include_reconstructed_ffpm(self):
        responses = (
            self.client.get(f"/api/v1/fusions/{self.gene_pair_id}", headers=self.headers()),
            self.client.get(f"/api/v1/breakpoints/{self.breakpoint_id}", headers=self.headers()),
            self.client.get(f"/api/v1/isoforms/{self.isoform_ids[0]}", headers=self.headers()),
        )
        for response in responses:
            self.assertEqual(response.status_code, 200)
            observations = response.json()["data"]["observations"]
            self.assertTrue(observations)
            for observation in observations:
                self.assertIn("ffpm", observation)
                self.assertEqual(observation["ffpm_type"], "RECONSTRUCTED_FFPM")
                self.assertIn("mapped_reads", observation)
                expected = (
                    round(observation["sample_support_reads"] * 1_000_000 / observation["mapped_reads"], 6)
                    if observation["mapped_reads"] else None
                )
                self.assertEqual(observation["ffpm"], expected)

    def test_normal_evidence_has_interpretation_limit(self):
        response = self.client.get(
            f"/api/v1/normal-evidence/{self.isoform_ids[0]}", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("evidence_limits", response.json()["meta"])

    def test_compare_limits_ids(self):
        response = self.client.post(
            "/api/v1/isoforms/compare",
            headers=self.headers(),
            json={"isoform_ids": self.isoform_ids},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["meta"]["requested"], 2)

    def test_missing_entity_returns_404(self):
        response = self.client.get("/api/v1/isoforms/DOES_NOT_EXIST", headers=self.headers())
        self.assertEqual(response.status_code, 404)

    def test_request_metadata_headers_are_present(self):
        response = self.client.get("/api/v1/methodology/normal", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertIn("X-Request-ID", response.headers)
        self.assertIn("X-Elapsed-Ms", response.headers)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_ffpm_methodology_is_explicit_and_bounded(self):
        response = self.client.get("/api/v1/methodology/ffpm", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        text = response.json()["data"]["text"]
        self.assertIn("support_reads", text)
        self.assertIn("mapped_reads", text)
        self.assertIn("not TPM", text)

    def test_stage3_research_endpoints_are_bounded_and_read_only(self):
        brief = self.client.get(
            f"/api/v1/research/gene-pairs/{self.gene_pair_id}/brief", headers=self.headers()
        )
        self.assertEqual(brief.status_code, 200)
        self.assertIn("evidence_profile", brief.json()["data"])
        self.assertTrue(brief.json()["meta"]["evidence_limits"])

        comparison = self.client.post(
            "/api/v1/research/cell-lines/compare",
            json={"cell_lines": ["MCF7", "K562"]}, headers=self.headers(),
        )
        self.assertEqual(comparison.status_code, 200)
        self.assertEqual(len(comparison.json()["data"]["profiles"]), 2)
        self.assertEqual(len(comparison.json()["data"]["pairwise_gene_pair_overlap"]), 1)

        landscape = self.client.get("/api/v1/landscape/cancers?limit=1", headers=self.headers())
        cancer = landscape.json()["data"][0]["cancer"]
        context = self.client.get(
            f"/api/v1/research/cancers/{cancer}/context?limit=3", headers=self.headers()
        )
        self.assertEqual(context.status_code, 200)
        self.assertLessEqual(len(context.json()["data"]["top_recurrent_gene_pairs"]), 3)

    def test_stage3_cell_line_comparison_rejects_duplicate_names(self):
        response = self.client.post(
            "/api/v1/research/cell-lines/compare",
            json={"cell_lines": ["MCF7", "MCF-7"]}, headers=self.headers(),
        )
        self.assertEqual(response.status_code, 422)

    def test_stage4_graph_and_annotation_coverage_are_provenance_bounded(self):
        graph = self.client.get(
            f"/api/v1/graph/gene_pair/{self.gene_pair_id}?limit=10", headers=self.headers()
        )
        self.assertEqual(graph.status_code, 200)
        payload = graph.json()
        self.assertEqual(payload["data"]["node"]["node_type"], "gene_pair")
        self.assertLessEqual(len(payload["data"]["edges"]), 10)
        self.assertGreaterEqual(len(payload["data"]["nodes"]), 1)
        self.assertEqual(payload["data"]["query_scope"]["max_depth"], 2)
        self.assertEqual(payload["data"]["query_scope"]["edge_limit"], 10)
        self.assertIn("status", payload["data"]["annotation_scope"])
        self.assertIn("database_annotation_count", payload["data"]["annotation_scope"])
        self.assertIn("evidence_summary", payload["data"])
        self.assertIn("structural_summary", payload["data"])
        for edge in payload["data"]["edges"]:
            for field in (
                "source_type", "source_id", "edge_type", "target_type",
                "target_id", "provenance",
            ):
                self.assertIn(field, edge)
        self.assertTrue(payload["meta"]["evidence_limits"])

        coverage = self.client.get("/api/v1/annotations/coverage", headers=self.headers())
        self.assertEqual(coverage.status_code, 200)
        self.assertIn(coverage.json()["data"]["domain_prediction_status"], {"NOT_IMPORTED", "IMPORTED"})


if __name__ == "__main__":
    unittest.main()

