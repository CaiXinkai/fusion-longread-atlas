# Private Atlas runtime

Use uv sync --locked --extra mcp at the repository root. Keep the existing
agent environment separate until its own regression suite passes.

## Runtime
Set ATLAS_STATE_DIR to an owner-only writable directory outside the web
root. Run atlas_runtime.journal() from the backend before starting the API.
Unset this variable to disable the journal. The agent_runs_v1 table retains
request IDs, routing mode, timing, status and counts for 30 days with cleanup
on subsequent writes. This is operational metadata, not evidence validation.
Treat the journal as private. Never point it at the scientific database.

## MCP
On the private server run ~/.local/bin/fusion-mcp over stdio. For local use set
ATLAS_SNAPSHOT to the absolute SQLite snapshot and run
uv run --locked --extra mcp python agent_backend/atlas_mcp.py.
Only overview and methodology are registered. No HTTP listener is required.

## Rollback
For the initial deployment, compare the live app hash to the released hash
before restoring the saved app.before from ~/atlas-stage-a7d05dd.
Move atlas-runtime.conf out of the pc-fria-agent.service.d directory,
reload user systemd and restart pc-fria-agent. Check /api/ready and a chat.
Retain the journal and research database. The independent MCP launcher can
be disabled by moving it outside the executable search path.
