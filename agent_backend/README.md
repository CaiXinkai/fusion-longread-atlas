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
