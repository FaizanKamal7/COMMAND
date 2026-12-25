"""Tests the OpenRouter key with one small Claude call. Run from the project folder:

    .venv\\Scripts\\python tools\\test_openrouter.py

Reads CLAUDE_API_KEY from .env. The key is never printed."""
import sys
from pathlib import Path

import httpx

NAME = "CLAUDE_API_KEY"
MODEL = "anthropic/claude-sonnet-5.5"
ENV = Path(__file__).resolve().parent.parent / ".env"


def read_key() -> str:
    for line in ENV.read_text(encoding="utf-8-sig").splitlines():
        name, found, value = line.partition("=")
        if found and name.strip() == NAME:
            return value.strip().strip("\"'")
    return ""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    key = read_key()
    if not key:
        sys.exit(f"{NAME} is missing or empty in {ENV}. Add the line {NAME}=sk-or-... and save the file.")
    if not key.startswith("sk-or-"):
        sys.exit(f"{NAME} is not an OpenRouter key: those start with sk-or-. Nothing was sent.")
    res = httpx.post("https://openrouter.ai/api/v1/chat/completions", timeout=60, headers={"Authorization": f"Bearer {key}"},
                     json={"model": MODEL, "max_tokens": 500,
                           "messages": [{"role": "user", "content": "Describe life in two sentences."}]})
    try:
        data = res.json()
    except ValueError:
        sys.exit(f"FAILED ({res.status_code}): {res.text[:300]}")
    if res.status_code >= 400 or "error" in data:
        sys.exit(f"FAILED ({res.status_code}): {data.get('error', data)}")
    usage = data.get("usage", {})
    print("THE KEY WORKS")
    print("Model: ", data.get("model"))
    print("Answer:", data["choices"][0]["message"]["content"])
    print(f"Tokens: {usage.get('prompt_tokens')} in, {usage.get('completion_tokens')} out. Cost: ${usage.get('cost', 'unknown')}")


if __name__ == "__main__":
    main()
