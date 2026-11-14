# PC-FRIA Potato/Hermes-style prototype

This prototype changes the Agent runtime, not the knowledge database. It keeps
the existing reviewed Skills and token-protected localhost Data API, while
adding a bounded plan → execute → observe → replan → synthesize loop.

It is an architectural adaptation, not a copy of Potato Agent source code.
Before importing upstream components, check the upstream license and preserve
the required attribution.

## What it adds

- up to six reviewed Skill calls per turn;
- cross-source bootstrap retrieval for research-synthesis questions;
- model-guided replanning after every observation or safe tool error;
- duplicate-call rejection and strict tool/parameter validation;
- follow-up entity recovery from recent conversation history;
- a public progress trace containing purposes and statuses, never hidden
  chain-of-thought;
- bounded evidence supplied to the model, with DOI/PMID citations collected
  from the original tool outputs;
- graceful degradation when Ollama is unavailable.

For reviewed cross-source research questions, graceful degradation uses the
deterministic evidence formatter after both Atlas and literature Skills return;
an Ollama outage therefore does not discard successfully retrieved evidence.

The model still cannot open SQLite, run shell commands, read arbitrary files or
access the network. Skill subprocesses retain the existing allowlist, timeout,
output limit and environment filtering.

## Enable locally

Start the Data API exactly as before. In the Agent environment add:

```bash
HERMES_AGENT_ENABLED=true
SKILL_AGENT_ENABLED=false
HERMES_MAX_TOOL_CALLS=6
HERMES_MAX_MODEL_CALLS=2
HERMES_MODEL_TIMEOUT=60
HERMES_MODEL_RETRIES=0
HERMES_TURN_TIMEOUT=240
HERMES_MAX_OBSERVATION_CHARS=24000
OLLAMA_ENABLED=true
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3:4b-instruct
```

Then start `run_local.py`. The existing `/api/chat` endpoint returns
`mode=hermes_agent` and a public execution trace under `evidence`.

For a server-side shadow test, bind the prototype to a different port before
changing the production systemd service:

```bash
set -a
source ~/.config/pc-fria/data-api.env
set +a
export HERMES_AGENT_ENABLED=true
export SKILL_AGENT_ENABLED=false
cd ~/fusion-longread-atlas-src/agent_backend
python -m uvicorn run_local:app --host 127.0.0.1 --port 18002
```

Recommended test questions:

1. `综合说明 BCR-ABL1 目前有哪些研究支持，证据是否一致？`
2. `其中哪些属于功能实验，哪些只是背景提及？`
3. `这些文献结论和 Atlas 样本观测是否处于同一证据层级？`

The first question retrieves both the Atlas research brief and typed literature
candidates. Follow-ups recover the fusion entity from conversation history.
Automatic claim classes remain candidates until source review.

## Acceptance boundary

This is a runtime prototype, not yet a claim-extraction upgrade. Potato-level
scientific interpretation additionally requires paragraph/section context,
study design, methods, samples, polarity, certainty and human review in the
literature evidence store, plus a real-question evaluation set.

