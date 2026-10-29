# Fusion Atlas Agent

Read-only question answering for the Pan-Cancer Fusion RNA Isoform Atlas. The
language model can call only parameterized tools; it cannot execute arbitrary
SQL. Without an API key the server remains usable in a limited local-query
mode.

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
export DEEPSEEK_MODEL=deepseek-flash
export FUSION_DATABASE=/absolute/path/fusion_longread_core.sqlite
python -m uvicorn run_local:app --host 127.0.0.1 --port 18000
```

## Production

Run `uvicorn app:app --host 127.0.0.1 --port 8000` behind an HTTPS reverse
proxy. Set `FUSION_DATABASE`, `OPENAI_MODEL`, `OPENAI_API_KEY`, and
`ALLOWED_ORIGINS` in the server environment. Configure the public frontend's
`<meta name="fusion-agent-api">` to the HTTPS backend origin. Add rate limits
and request logging at the reverse proxy before opening the endpoint publicly.

## Tests

```powershell
python -m unittest test_fusion_tools.py
```
