"""Cheap picture checks with a Gemini vision model. Each call returns one JSON object and its cost."""
import base64
from pathlib import Path

import httpx

from . import ai, config

API = "https://generativelanguage.googleapis.com/v1beta"


def _part(path: Path) -> dict:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return {"inlineData": {"mimeType": mime, "data": base64.b64encode(path.read_bytes()).decode()}}


async def ask(prompt: str, images: list[Path]) -> tuple[dict | None, float, int, int]:
    """Returns (answer, cost in US dollars, tokens in, tokens out). images: the picture to check first, then references."""
    body = {"contents": [{"role": "user", "parts": [*map(_part, images), {"text": prompt + " Reply with one JSON object only."}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    async with httpx.AsyncClient(timeout=90) as client:
        res = await client.post(f"{API}/models/{config.VISION_MODEL}:generateContent", json=body,
                                headers={"x-goog-api-key": config.GEMINI_API_KEY})
    if res.status_code >= 400:
        raise ValueError(f"Google picture check answered with error {res.status_code}.")
    data = res.json()
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    use = data.get("usageMetadata", {})
    tokens_in, tokens_out = use.get("promptTokenCount", 0), use.get("candidatesTokenCount", 0) + use.get("thoughtsTokenCount", 0)
    answer = ai.parse_object("".join(p.get("text", "") for p in parts))
    return answer, config.cost(config.VISION_MODEL, tokens_in, tokens_out), tokens_in, tokens_out
