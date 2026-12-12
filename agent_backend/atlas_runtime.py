"""Shared dispatch and opt-in, content-free execution journal."""
import logging
import os
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

SCHEMA = """CREATE TABLE IF NOT EXISTS agent_runs_v1(
    trace_id TEXT PRIMARY KEY, started INTEGER NOT NULL, mode TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL, outcome TEXT NOT NULL,
    tools INTEGER NOT NULL, citations INTEGER NOT NULL)"""


def journal(row=None):
    directory = os.getenv("ATLAS_STATE_DIR")
    if not directory:
        return
    root = Path(directory)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "agent_runs.sqlite", timeout=0.2)) as db, db:
        db.execute(SCHEMA)
        if row:
            db.execute("INSERT INTO agent_runs_v1 VALUES (?,?,?,?,?,?,?)", row)
            db.execute("DELETE FROM agent_runs_v1 WHERE started < ?", (int(time.time()) - 2592000,))
        else:
            db.execute("CREATE INDEX IF NOT EXISTS runs_started ON agent_runs_v1(started)")


def dispatch(request, mode, handlers):
    start = time.monotonic()
    trace = uuid.uuid4().hex
    started = int(time.time())
    outcome, tools, citations = "error", 0, 0
    try:
        result = handlers[mode](request)
        if not result.request_id:
            result.request_id = trace
        trace = result.request_id
        tools = len(result.tools_used)
        citations = len(result.citations)
        outcome = "ok"
        return result
    finally:
        try:
            journal((trace, started, mode, int((time.monotonic()-start)*1000),
                     outcome, tools, citations))
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).warning("Agent journal unavailable")
