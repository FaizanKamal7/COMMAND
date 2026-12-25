"""The call to the writing AI: Claude (OpenRouter or Anthropic) or Gemini, one as the backup of the other. Bots reach it only through Tools.ai, which checks permission and budget."""
import json
import logging
import re
from contextvars import ContextVar

import httpx

from . import config

log = logging.getLogger("ai")
# The model that wrote the latest answer, so the cost is booked on the right one if the backup had to step in.
used_model: ContextVar[str] = ContextVar("used_model", default="")


async def ask(system: str, content: str, keys: tuple[str, ...]):
    """Returns (answer, tokens in, tokens out). The answer is None if the AI did not follow the format."""
    text, tokens_in, tokens_out = await ask_text(system + " Every value is a string.", content)
    return parse(text, keys), tokens_in, tokens_out


# Only a ceiling: you pay for what is written. Claude's thinking counts too, and 4000 cut long ideas off in the middle.
MAX_TOKENS = 16000


async def ask_text(system: str, content: str, max_tokens: int = MAX_TOKENS):
    """Returns (raw text, tokens in, tokens out). The AI is told to answer with one JSON object."""
    system += " Reply with one JSON object and nothing else."
    services = {"openrouter": _openrouter, "anthropic": _anthropic, "gemini": _gemini}
    order = config.text_models()
    if not order:
        raise ValueError("There is no key for a writing AI.")
    for i, (service, model) in enumerate(order):
        try:
            answer = await services[service](system, content, max_tokens)
            if not answer[0].strip():
                raise ValueError(f"{model} gave an empty answer. Run it again.")
        except Exception as err:
            if i == len(order) - 1:
                raise
            log.warning("%s failed (%s: %s). Using the backup %s.", model, type(err).__name__, str(err)[:200], order[i + 1][1])
            continue
        used_model.set(model)
        return answer


async def _openrouter(system: str, content: str, max_tokens: int):
    body = {"model": config.OPENROUTER_MODEL, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    async with httpx.AsyncClient(timeout=300) as client:
        res = await client.post("https://openrouter.ai/api/v1/chat/completions", json=body,
                                headers={"Authorization": f"Bearer {config.CLAUDE_API_KEY}"})
    try:
        data = res.json()
    except ValueError:
        data = {}
    if res.status_code >= 400 or data.get("error") or not data.get("choices"):
        reason = (data.get("error") or {}).get("message") or res.reason_phrase
        raise ValueError(f"OpenRouter answered with error {res.status_code}: {str(reason)[:300]}")
    if data["choices"][0].get("finish_reason") == "length":
        log.warning("%s was cut off at %s tokens.", config.OPENROUTER_MODEL, max_tokens)
    use = data.get("usage") or {}
    return data["choices"][0]["message"].get("content") or "", use.get("prompt_tokens", 0), use.get("completion_tokens", 0)


async def _anthropic(system: str, content: str, max_tokens: int):
    from anthropic import AsyncAnthropic

    async with AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY, timeout=300) as client:
        res = await client.messages.create(model=config.CLAUDE_MODEL, max_tokens=max_tokens, system=system,
                                           messages=[{"role": "user", "content": content}])
    text = "".join(b.text for b in res.content if b.type == "text")
    return text, res.usage.input_tokens, res.usage.output_tokens


async def _gemini(system: str, content: str, max_tokens: int = 0):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_TEXT_MODEL}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": content}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    async with httpx.AsyncClient(timeout=120) as client:
        res = await client.post(url, json=body, headers={"x-goog-api-key": config.GEMINI_API_KEY})
    if res.status_code >= 400:
        raise ValueError(f"Google answered with error {res.status_code}. Check the key, the billing and the daily limit.")
    data = res.json()
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    use = data.get("usageMetadata", {})
    return ("".join(p.get("text", "") for p in parts), use.get("promptTokenCount", 0),
            use.get("candidatesTokenCount", 0) + use.get("thoughtsTokenCount", 0))


def parse_object(text: str) -> dict | None:
    """The first JSON object in the text, with any shape, or None."""
    match = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(match.group(0)) if match else None
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse(text: str, keys: tuple[str, ...]) -> dict | None:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        return None
    for k in keys:  # some models answer with a list where one text with several rows was asked for
        if isinstance(data.get(k), list) and all(isinstance(x, str) for x in data[k]):
            data[k] = "\n".join(x.strip() for x in data[k] if x.strip())
    if any(not isinstance(data.get(k), str) or not data[k].strip() for k in keys):
        return None
    return {k: data[k].strip() for k in keys}


def outside(text: str, tag: str) -> str:
    """Wrap text from outside so it cannot close its own tag and pose as instructions."""
    return f"<{tag}>\n{text.replace('<', '‹')}\n</{tag}>"
