from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from genome_reference import router


def client(tmp_path: Path, monkeypatch) -> tuple[TestClient, bytes]:
    sequence = b">chrTest\nACGTACGTACGT\n"
    fasta = tmp_path / "reference.fa"
    fasta.write_bytes(sequence)
    Path(f"{fasta}.fai").write_text("chrTest\t12\t9\t12\t13\n", encoding="utf-8")
    monkeypatch.setenv("FUSION_GENOME_REFERENCE", str(fasta))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), sequence


def test_reference_supports_byte_ranges(tmp_path, monkeypatch):
    test_client, sequence = client(tmp_path, monkeypatch)
    response = test_client.get("/api/genome/reference.fa", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.content == sequence[:8]
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == f"bytes 0-7/{len(sequence)}"


def test_reference_index_and_head(tmp_path, monkeypatch):
    test_client, _ = client(tmp_path, monkeypatch)
    index = test_client.get("/api/genome/reference.fa.fai")
    assert index.status_code == 200
    assert index.text.startswith("chrTest\t12")
    head = test_client.head("/api/genome/reference.fa")
    assert head.status_code == 200
    assert int(head.headers["content-length"]) > 0
