# Atlas development
- Read PROJECT_MEMORY.md and the affected MODULE.md before changes.
- Keep research snapshots read-only. Never commit raw reads, identifiers, local paths, credentials or runtime journals.
- Preserve the canonical pipeline and record input versions, code revision and output checksums for releases.
- Run python analysis/pipeline/verify_canonical_layout.py and python -m unittest discover from agent_backend (layout check from root).
- Keep deterministic routes and provider fallbacks covered. Check readiness and rollback after deployment.
