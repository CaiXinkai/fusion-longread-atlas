"""Lazy, read-only PostgreSQL connection factory for future API resources."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator


class PostgreSQLNotConfigured(RuntimeError):
    pass


class ReadOnlyPostgreSQL:
    """Open transactions that PostgreSQL itself enforces as read-only.

    Endpoint-specific SQL is deliberately absent until the reviewed PostgreSQL
    views and their field contract are supplied.
    """

    def __init__(self, dsn: str | None = None, statement_timeout_ms: int = 30_000):
        self.dsn = dsn if dsn is not None else os.getenv("FUSION_POSTGRES_DSN", "")
        self.statement_timeout_ms = max(100, min(int(statement_timeout_ms), 120_000))

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if not self.dsn:
            raise PostgreSQLNotConfigured("FUSION_POSTGRES_DSN is not configured")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("Install psycopg[binary] to use PostgreSQL resources") from exc
        with psycopg.connect(
            self.dsn,
            autocommit=False,
            row_factory=dict_row,
            options=(
                "-c default_transaction_read_only=on "
                f"-c statement_timeout={self.statement_timeout_ms} "
                "-c lock_timeout=5000 -c idle_in_transaction_session_timeout=30000"
            ),
        ) as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION READ ONLY")
                yield connection
