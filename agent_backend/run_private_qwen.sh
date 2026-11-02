#!/usr/bin/env bash
set -euo pipefail

# Private deployment: browser -> SSH tunnel -> FastAPI -> local Ollama -> SQLite.
# Cloud model credentials are deliberately removed from this process.
unset OPENAI_API_KEY
unset DEEPSEEK_API_KEY

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

export OLLAMA_ENABLED=true
export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
export OLLAMA_MODEL="${OLLAMA_MODEL:-qwen3:4b-instruct}"
export OLLAMA_TIMEOUT="${OLLAMA_TIMEOUT:-30}"
export OLLAMA_RETRIES="${OLLAMA_RETRIES:-0}"
export OLLAMA_NUM_CTX="${OLLAMA_NUM_CTX:-8192}"
export OLLAMA_TEMPERATURE="${OLLAMA_TEMPERATURE:-0.1}"
export SKILL_AGENT_ENABLED="${SKILL_AGENT_ENABLED:-true}"
export FUSION_DATA_API_URL="${FUSION_DATA_API_URL:-http://127.0.0.1:18100}"

PYTHON_BIN="${PYTHON_BIN:-/home/cxk/fusion-agent-env/bin/python}"
AGENT_HOST="${AGENT_HOST:-127.0.0.1}"
AGENT_PORT="${AGENT_PORT:-18000}"

case "${AGENT_HOST}" in
  127.0.0.1|localhost) ;;
  *)
    echo "Private Agent must bind only to loopback, not: ${AGENT_HOST}" >&2
    exit 1
    ;;
esac

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "Python executable is unavailable: ${PYTHON_BIN}" >&2
  exit 1
fi
if [[ "${SKILL_AGENT_ENABLED}" != "true" ]]; then
  export FUSION_DATABASE="${FUSION_DATABASE:-${PROJECT_DIR}/fusion_longread_core.sqlite}"
  if [[ ! -r "${FUSION_DATABASE}" ]]; then
    echo "SQLite database is unavailable or unreadable: ${FUSION_DATABASE}" >&2
    exit 1
  fi
fi
if [[ -z "${DATA_API_TOKEN:-}" ]]; then
  echo "DATA_API_TOKEN must be set for the internal data API." >&2
  exit 1
fi
if command -v curl >/dev/null 2>&1; then
  if ! curl --silent --show-error --fail --max-time 5 "${OLLAMA_BASE_URL}/api/tags" >/dev/null; then
    echo "Ollama is not reachable at ${OLLAMA_BASE_URL}. Start 'ollama serve' first." >&2
    exit 1
  fi
  if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/check_data_api_ready.py"; then
    echo "Read-only data API is not ready at ${FUSION_DATA_API_URL}." >&2
    exit 1
  fi
fi
if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/check_local_model.py" >/dev/null; then
  echo "Configured Ollama model is unavailable: ${OLLAMA_MODEL}" >&2
  echo "Install it with: ollama pull ${OLLAMA_MODEL}" >&2
  exit 1
fi

cd "${SCRIPT_DIR}"
exec "${PYTHON_BIN}" -m uvicorn run_local:app \
  --host "${AGENT_HOST}" \
  --port "${AGENT_PORT}" \
  --log-level info
