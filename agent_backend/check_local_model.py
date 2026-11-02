"""Check localhost Ollama and the configured model without loading it."""
import json

from skill_llm import OllamaClient, OllamaUnavailable


if __name__ == "__main__":
    try:
        status = OllamaClient().status()
        print(json.dumps(status, ensure_ascii=False, indent=2))
        if not status["model_available"]:
            raise SystemExit(2)
    except OllamaUnavailable as exc:
        print(json.dumps({"reachable": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)
