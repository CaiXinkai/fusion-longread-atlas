# Fusion Atlas Agent

Read-only question answering for the Pan-Cancer Fusion RNA Isoform Atlas.
Reviewed Skills remain the preferred path. When `NL2SQL_ENABLED=true`, questions
that do not match a Skill may use the guarded NL2SQL fallback described in
`NL2SQL_SECURITY.md`; this is not unrestricted database access.

Research synthesis questions can use the bounded multi-Skill planner described
in `RESEARCH_AGENT_ARCHITECTURE.md`. Typed literature claims, declarative
read-only aggregates, denominator clarification and an optional disabled-by-
default JSON analysis sandbox extend question coverage without exposing raw
SQLite, shell, filesystem or network access to the model.

An opt-in Potato/Hermes-style iterative prototype is documented in
`HERMES_PROTOTYPE.md`. It reuses the reviewed PC-FRIA Skills and Data API while
adding plan → execute → observe → replan → synthesize behavior. Enable it with
`HERMES_AGENT_ENABLED=true`; it takes precedence over `SKILL_AGENT_ENABLED` and
should first be shadow-tested on a separate port.

Schema 1.3 adds transparent component-wise evidence profiles for gene pairs,
breakpoints and isoforms. The reviewed `evidence-summary` Skill reports
recurrence breadth, reconstructed FFPM, normal-background state, sequence
coverage and an explicit observational tier. The tier is never a pathogenicity,
oncogenicity, functional-validation or clinical grade.

The approved requirements, data scope, execution boundaries and deployment
baseline are recorded in `REQUIREMENTS_AND_BOUNDARIES.md`.

The independent database-facing service is implemented in `data_api/`. It is
the only Agent component that opens SQLite and is intended to listen on
`127.0.0.1:18100`; see `data_api/README.md`.

Reviewed model-facing Skill packages are stored under `skills/`. Their closed
manifest format is documented in `skills/SKILL_FORMAT.md`; `skill_schema.py`
loads and validates packages without executing them. Skill scripts can call
only the localhost read-only data API through `skill_support.py`.

`skill_executor.py` provides the fail-closed registry and subprocess runner.
It applies an explicit allowlist, validates structured parameters, executes a
fixed script with `shell=False` in a disposable working directory, limits time
and output, strips unrelated secrets from the child environment, validates the
JSON envelope and records a script SHA-256 plus execution status.

`skill_llm.py` provides the localhost-only Ollama/Qwen routing layer. The model
first sees only compact Skill summaries and must return a schema-constrained
plan. After execution, only the selected Skill instructions, evidence limits
and bounded JSON result are supplied for Chinese or English answer generation.
Invalid plans are repaired once and then fall back to a small deterministic
router. `check_local_model.py` verifies that Ollama is reachable and the
configured model tag is installed without loading the model.

`skill_agent.py` is the one-turn orchestration loop used by `/api/chat` when
`SKILL_AGENT_ENABLED=true`. It assigns a request ID, routes the question,
executes at most one allowlisted Skill, marks empty results, generates a bounded
evidence-grounded answer, derives entity links and writes metadata-only audit
logs. Tool errors return safe localized messages and are never sent back to the
model as trusted evidence.

The guarded NL2SQL fallback exposes a compact semantic catalog to the model,
requires one parameterized SELECT/WITH statement, validates its AST twice,
and executes it only inside the token-protected localhost Data API. SQLite is
opened immutable/read-only with a column authorizer, deadline, plan and row
limits. SQL text, questions and credentials are excluded from response and
audit metadata. Set `NL2SQL_ENABLED=false` for Skill-only operation.

## Local run

```powershell
cd agent_backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:OPENAI_API_KEY = "your-server-side-key"   # optional
python run_local.py
```

Open `http://127.0.0.1:8000/agent.html`. Never add the API key to `docs/`, a
JavaScript file, GitHub Pages settings, or a public repository.

The Agent page reports backend/model connectivity, displays the reviewed Skill
and data-release metadata returned with each answer, and provides local clear
and JSON-download controls. Its progress labels describe the bounded
select/load/query/compose pipeline; they do not expose model reasoning. The
responsive Chinese/English interface sends no API keys or database credentials
to the browser.

Stage 9 internal acceptance and adversarial checks are documented in
`STAGE9_ACCEPTANCE.md`. Run `python run_stage9_acceptance.py` before deploying a
new private build; the runner produces only a non-sensitive summary and does
not require a live Ollama instance.

The no-sudo, loopback-only server deployment bundle is documented in
`STAGE10_PRIVATE_DEPLOYMENT.md`. It includes user-systemd installation,
non-sensitive readiness checking, reversible removal and a complete deployment
validation runner.

Stage 11 upload and live end-to-end instructions are in
`STAGE11_SERVER_E2E.md`. The PowerShell bundle uploader excludes local virtual
environments, databases and secrets; the live runner tests bilingual Skill
routing without recording questions or answers.

Stage 3 research workflows and their evidence-boundary evaluation are in
`STAGE3_RESEARCH_AGENT.md`. The offline evaluator checks deterministic routing,
bilingual evidence wording and prohibited-claim boundaries without recording
questions or answers.

Stage 4 introduces provenance-rich optional external annotations and a bounded
fusion/isoform evidence graph (SQLite schema 1.4). See
`analysis/database/STAGE4_EVIDENCE_GRAPH.md`; missing domain predictions remain
explicitly `NOT_IMPORTED` rather than being interpreted as negative results.

## Private local model (Ollama)

Run Ollama on the same host, pull `qwen3:4b-instruct`, and start the backend
with these variables. The model can select only the same parameterized,
read-only database tools as the hosted-model path.

```bash
ollama pull qwen3:4b-instruct
export OLLAMA_ENABLED=true
export OLLAMA_BASE_URL=http://127.0.0.1:11434
export OLLAMA_MODEL=qwen3:4b-instruct
export FUSION_DATABASE=/absolute/path/fusion_longread_core.sqlite
python -m uvicorn run_local:app --host 127.0.0.1 --port 18000
```

Do not start a local model on a shared GPU until its owner or administrator
confirms that sufficient memory and compute are available.

For the private server layout used by this project, the included launcher
disables cloud credentials, checks the database and Ollama endpoint, and binds
FastAPI only to localhost:

```bash
chmod 700 run_private_qwen.sh
FUSION_DATABASE=/home/cxk/PC-FRIA_agent/fusion_longread_core.sqlite \
  ./run_private_qwen.sh
```

## DeepSeek API

DeepSeek uses the OpenAI-compatible Chat Completions tool interface. Keep the
key in the server process environment, never in frontend files or Git.

```bash
read -s -p "DeepSeek API key: " DEEPSEEK_API_KEY; echo
export DEEPSEEK_API_KEY
export DEEPSEEK_BASE_URL=https://api.deepseek.com
export DEEPSEEK_MODEL=deepseek-chat
export FUSION_DATABASE=/absolute/path/fusion_longread_core.sqlite
python -m uvicorn run_local:app --host 127.0.0.1 --port 18000
```

When `HERMES_AGENT_ENABLED=true`, the web UI can switch the bounded Hermes
synthesis provider per request while keeping the same reviewed Skills and
read-only Data API. Configure `DEEPSEEK_API_KEY` only in the server process;
the browser receives provider availability but never the key, model URL, or
credential. `HERMES_MODEL_PROVIDER=ollama` controls the initial selection.

## Production

Run `uvicorn app:app --host 127.0.0.1 --port 8000` behind an HTTPS reverse
proxy. Set `FUSION_DATABASE`, `OPENAI_MODEL`, `OPENAI_API_KEY`, and
`ALLOWED_ORIGINS` in the server environment. Configure the public frontend's
`<meta name="fusion-agent-api">` to the HTTPS backend origin. Add rate limits
and request logging at the reverse proxy before opening the endpoint publicly.

## Tests

```powershell
python -m unittest discover -p "test*.py"
```

Run the stage-3 research evaluation separately with:

```powershell
python run_stage3_research_eval.py --json-report stage3-research-report.json
```
