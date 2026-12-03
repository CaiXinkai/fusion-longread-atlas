import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import blast_service


class BlastServiceTests(unittest.TestCase):
    def test_normalize_fasta_rna_and_iupac(self):
        self.assertEqual(blast_service.normalize_query(">q\nACGU RYSWKMBDHVNACGTACGT"), "ACGTRYSWKMBDHVNACGTACGT")

    def test_rejects_short_and_non_nucleotide_input(self):
        for value in ("ACGT", "ACGTACGTACGTACGTACGX"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                blast_service.normalize_query(value)

    def test_fixed_command_and_parsed_alignment(self):
        manifest = {"subjects": {"seq_00000001": {"fusion": "EML4--ALK", "pair_id": "EML4|ALK"}}}
        row = "seq_00000001\t99.5\t100\t80\t1e-20\t180\t1\t100\t300\t201\t125\t900\t0\t0\tACGT\tACGT\n"
        with patch("blast_service.subprocess.run", return_value=subprocess.CompletedProcess([], 0, row, "")) as run:
            hits = blast_service._run_blast("A" * 125, 5, manifest)
        command = run.call_args.args[0]
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertEqual(command[0], blast_service.BLASTN)
        self.assertEqual(command[command.index("-max_target_seqs") + 1], "5")
        self.assertEqual(command[command.index("-num_threads") + 1], str(blast_service.BLAST_THREADS))
        self.assertEqual(hits[0]["orientation"], "-")
        self.assertEqual(hits[0]["query_coverage"], 80.0)

    def test_api_unavailable_without_manifest(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(blast_service, "BLAST_MANIFEST", Path(tmp) / "missing.json"):
            app = __import__("fastapi").FastAPI()
            app.include_router(blast_service.router)
            response = TestClient(app).post("/api/sequence/blast", json={"sequence": "A" * 30})
            self.assertEqual(response.status_code, 503)

    def test_rejects_manifest_paths_outside_database_directory(self):
        manifest = {
            "database_type": "nucl", "release_id": "r1",
            "database_files": ["../outside.ndb"], "subjects": {},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with patch.object(blast_service, "BLAST_MANIFEST", path), self.assertRaises(RuntimeError):
                blast_service.load_manifest()


if __name__ == "__main__":
    unittest.main()
