"""Fail-closed read-only SQLite execution for validated NL2SQL."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .catalog import SAFE_SCHEMA
from .validator import ValidatedSQL


class NL2SQLExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class SQLResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: float
    plan: list[str]
    query_id: str


class ReadOnlySQLExecutor:
    def __init__(self, database: str | Path, timeout_seconds: float = 30, max_rows: int = 100, max_plan_steps: int = 80):
        self.database = Path(database).resolve()
        if not self.database.is_file():
            raise FileNotFoundError(self.database)
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.max_rows = max(1, min(int(max_rows), 500))
        self.max_plan_steps = max(1, int(max_plan_steps))

    @staticmethod
    def _authorizer(action: int, arg1: str | None, arg2: str | None, _db: str | None, _source: str | None) -> int:
        if action == sqlite3.SQLITE_READ:
            table = (arg1 or "").lower()
            column = arg2 or ""
            return sqlite3.SQLITE_OK if table in SAFE_SCHEMA and column in SAFE_SCHEMA[table] else sqlite3.SQLITE_DENY
        if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def execute(self, query: ValidatedSQL) -> SQLResult:
        started = time.monotonic()
        deadline = started + self.timeout_seconds
        uri = f"file:{self.database.as_posix()}?mode=ro&immutable=1"
        db = sqlite3.connect(uri, uri=True, timeout=2.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.set_authorizer(self._authorizer)
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5_000)
        try:
            plan_rows = db.execute("EXPLAIN QUERY PLAN " + query.sql, query.parameters).fetchall()
            if len(plan_rows) > self.max_plan_steps:
                raise NL2SQLExecutionError("Query plan exceeds the allowed complexity")
            plan = [str(row[3])[:300] for row in plan_rows]
            if any("CARTESIAN" in item.upper() for item in plan):
                raise NL2SQLExecutionError("Cartesian query plans are not allowed")
            wrapped = f"SELECT * FROM ({query.sql}) AS nl2sql_result LIMIT {self.max_rows + 1}"
            cursor = db.execute(wrapped, query.parameters)
            fetched = cursor.fetchall()
            columns = [item[0] for item in cursor.description or ()]
        except sqlite3.DatabaseError as exc:
            message = str(exc).lower()
            if "interrupted" in message:
                raise NL2SQLExecutionError("Query exceeded its execution time limit") from exc
            if "not authorized" in message or "access" in message:
                raise NL2SQLExecutionError("Query attempted an unauthorized database operation") from exc
            raise NL2SQLExecutionError("Validated query could not be executed") from exc
        finally:
            db.set_progress_handler(None, 0)
            db.set_authorizer(None)
            db.close()
        truncated = len(fetched) > self.max_rows
        fetched = fetched[: self.max_rows]
        rows = [dict(row) for row in fetched]
        query_id = hashlib.sha256(query.query_fingerprint_material.encode("utf-8")).hexdigest()[:16]
        return SQLResult(
            columns=columns, rows=rows, row_count=len(rows), truncated=truncated,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
            plan=plan, query_id=query_id,
        )


class DataAPISQLExecutor:
    """Send an already validated query to the localhost-only data service."""

    def __init__(self, base_url: str, token: str, timeout_seconds: float = 35):
        self.url = base_url.rstrip("/") + "/api/v1/internal/nl2sql"
        self.token = token
        self.timeout_seconds = timeout_seconds

    def execute(self, query: ValidatedSQL) -> SQLResult:
        body = json.dumps({"sql": query.sql, "parameters": list(query.parameters)}).encode("utf-8")
        request = Request(
            self.url, data=body, method="POST",
            headers={"Content-Type": "application/json", "X-Internal-Token": self.token},
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.load(response)
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            raise NL2SQLExecutionError("The internal NL2SQL data service rejected or failed the query") from exc
        data = payload.get("data", {})
        return SQLResult(
            columns=list(data.get("columns", [])), rows=list(data.get("rows", [])),
            row_count=int(data.get("row_count", 0)), truncated=bool(data.get("truncated", False)),
            duration_ms=float(data.get("duration_ms", 0)), plan=[], query_id=str(data.get("query_id", "")),
        )
