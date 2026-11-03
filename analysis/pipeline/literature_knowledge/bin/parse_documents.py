#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, utc_now, write_jsonl


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def parse_jats(path: Path) -> tuple[str, list[dict]]:
    root = ET.parse(path).getroot(); sections = []
    local = lambda node: node.tag.rsplit("}", 1)[-1]
    # JATS uses body/sec/title; GROBID TEI uses text/body/div/head and namespaces.
    section_nodes = [node for node in root.iter() if local(node) in {"sec", "div"}]
    for sec in section_nodes:
        heading = next((x for x in sec if local(x) in {"title", "head"}), None)
        title = clean("".join(heading.itertext())) if heading is not None else ""
        paragraphs = [clean("".join(p.itertext())) for p in sec if local(p) == "p"]
        text = "\n".join(x for x in paragraphs if x)
        if text: sections.append({"title": title or "body", "text": text})
    abstract = " ".join(clean("".join(x.itertext())) for x in root.iter() if local(x) == "abstract")
    return "\n".join([abstract] + [x["text"] for x in sections]).strip(), sections


def parse_pdf(path: Path, grobid_url: str) -> tuple[str, list[dict], str]:
    if grobid_url:
        boundary = "----fusionkb"; data = path.read_bytes()
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"input\"; filename=\"{path.name}\"\r\n"
                "Content-Type: application/pdf\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(grobid_url.rstrip("/") + "/api/processFulltextDocument", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=300) as response:
            with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as tmp: tmp.write(response.read()); tmp_path = Path(tmp.name)
        try: text, sections = parse_jats(tmp_path)
        finally: tmp_path.unlink(missing_ok=True)
        return text, sections, "grobid"
    try:
        done = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True, timeout=300)
        return clean(done.stdout), [{"title": "full_text", "text": clean(done.stdout)}], "pdftotext"
    except (FileNotFoundError, subprocess.SubprocessError):
        try:
            from pypdf import PdfReader
            pages = [clean(page.extract_text() or "") for page in PdfReader(str(path)).pages]
            return "\n".join(pages), [{"title": f"page_{i+1}", "text": x} for i, x in enumerate(pages)], "pypdf"
        except ImportError as exc:
            raise RuntimeError("PDF requires GROBID, pdftotext, or pypdf") from exc


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--articles", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True); ap.add_argument("--documents", type=Path, required=True)
    ap.add_argument("--grobid-url", default=""); ap.add_argument("--output", type=Path, required=True); args = ap.parse_args()
    manifests = {x["article_id"]: x for x in read_jsonl(args.manifest)}; rows = []
    for article in read_jsonl(args.articles):
        manifest = manifests.get(article["article_id"], {}); text = article.get("abstract") or ""; sections = []
        parser = "metadata_abstract"; error = None; local = manifest.get("local_path")
        try:
            if local:
                path = args.documents / local
                if path.suffix.lower() == ".xml": text, sections = parse_jats(path); parser = "jats_xml"
                elif path.suffix.lower() == ".pdf": text, sections, parser = parse_pdf(path, args.grobid_url)
                else: text = path.read_text(encoding="utf-8"); sections = [{"title":"full_text", "text":text}]; parser = "plain_text"
        except Exception as exc: error = f"{type(exc).__name__}: {exc}"
        rows.append({"article_id": article["article_id"], "title": article.get("title", ""),
                     "abstract": article.get("abstract", ""), "text": text, "sections": sections,
                     "parser": parser, "parser_version": "0.1", "parsed_at": utc_now(), "error": error})
    write_jsonl(args.output, rows); print(f"Parsed {len(rows)} articles")
    return 0


if __name__ == "__main__": raise SystemExit(main())
