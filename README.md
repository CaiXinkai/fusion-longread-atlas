# Fusion Long-read Atlas

A reproducible long-read fusion analysis project with a normalized SQLite core
and a static, privacy-conscious browser for the current high-confidence result.

- Browser source: `docs/`, served only by the project's private deployment stack; GitHub Pages is not a deployment target.
- Database design: `analysis/database/DATABASE_DESIGN.md`
- Ordered production pipeline: `analysis/pipeline/core/`
- Formal analysis results: `analysis/result/`
- Database builder: `analysis/pipeline/core/09_build_fusion_database.py`
- Frontend data exporter: `analysis/pipeline/core/11_export_public_site_data.py`
- Evidence-grounded database Agent: `agent_backend/README.md`
- Fusion RNA isoform 序列获取终版流程：`analysis/pipeline/mature_isoform/README.md`

The public frontend includes `docs/agent.html`. Its companion FastAPI service
uses parameterized, read-only database tools and can optionally use the OpenAI
Responses API for natural-language tool routing. API keys remain server-side;
without a key the service provides a limited deterministic query mode.

Raw reads, alignments, sample paths, intermediate results, local databases and
research documents are intentionally excluded from version control.
