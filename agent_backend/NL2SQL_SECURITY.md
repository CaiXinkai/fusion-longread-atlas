# Guarded NL2SQL fallback

This feature expands analytical coverage without granting the model arbitrary
SQLite access. Reviewed Skills are still routed first; NL2SQL is used only when
no Skill matches and `NL2SQL_ENABLED=true`.

## Request path

1. Qwen receives only the allowlisted semantic catalog and returns structured
   JSON: action, parameterized SQL, scalar parameters and interpretation.
2. The Agent parses the SQL AST and permits exactly one SELECT/WITH query.
3. The query is sent with `DATA_API_TOKEN` to the loopback-only Data API.
4. The Data API repeats AST validation and executes against an immutable,
   read-only SQLite connection with a column authorizer.
5. Time, plan complexity and result rows are bounded. Only the bounded result
   is passed to the answer composer.

## Fail-closed policy

- Only tables and columns in `nl2sql/catalog.py` are visible.
- Raw paths, source metadata and full biological sequences are absent.
- DDL, DML, PRAGMA, ATTACH, extension/file functions, multiple statements,
  SELECT-star and cross/unconstrained joins are rejected.
- Literal user values must be qmark parameters, never interpolated SQL.
- SQLite independently denies non-allowlisted table/column reads and all
  writes, even if validation were bypassed.
- Browser responses expose a query fingerprint, tables, row count, truncation
  and timing, but not SQL text, tokens, database paths or stored questions.

## Private-server configuration

```ini
NL2SQL_ENABLED=true
NL2SQL_TIMEOUT=30
NL2SQL_MAX_ROWS=100
NL2SQL_MAX_PLAN_STEPS=80
```

Restart both `pc-fria-data-api` and `pc-fria-agent` after changing these values.
To roll back instantly, set `NL2SQL_ENABLED=false` and restart both services.

## Verification

```bash
cd /data4/cxk/PC-FRIA_database/current/agent_backend
set -a
source /data4/cxk/PC-FRIA_database/config/private.env
set +a
/home/cxk/fusion-agent-env/bin/python -m unittest test_nl2sql data_api.test_api
```

The feature is intended for research exploration. Generated aggregates remain
database observations and do not establish pathogenicity, prevalence or
clinical actionability.
