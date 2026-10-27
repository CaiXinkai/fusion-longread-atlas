"""Serve the API and existing docs directory together for local testing."""
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles

from app import app


DOCS = Path(__file__).resolve().parents[1] / "docs"
app.mount("/", StaticFiles(directory=DOCS, html=True), name="site")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)

