"""Where new music comes from. Each provider returns {"data", "model", "prompt", "cost", "licence"}; music.add() stores it.

Tracks you make in the ACE Music web app are not made here: they come in through music.upload().
Never add MusicGen, Stable Audio Open or YuE: they may not be used commercially."""
import asyncio
import base64
import binascii
import io
import json
import math
import os
import struct
import time
import wave

import httpx

from . import config, music

OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
LOCAL = (os.getenv("ACESTEP_URL") or "http://127.0.0.1:8001").rstrip("/")
LYRIA = "google/lyria-3-clip-preview"
LYRIA_LICENCE = ("Made with Google Lyria 3 through OpenRouter, under Google's and OpenRouter's terms. The sound carries Google's "
                 "inaudible SynthID watermark, which marks it as AI-made.")
PROVIDERS = {
    "openrouter-lyria-free": dict(label="Lyria 3 clip, free (not available on 26 Dec 2026)", model=f"{LYRIA}:free", price=0.0),
    "openrouter-lyria": dict(label="Lyria 3 clip, paid", model=LYRIA, price=0.04),
    "local-acestep": dict(label="ACE-Step on this computer", model="acestep-v15-turbo", price=0.0),
}
FREE = "openrouter-lyria-free"
DEFAULT = "upload"  # your own tracks; the free Lyria model was not available on 26 December 2026


class Failed(ValueError):
    """The service made no track. status: its answer code; limits: what it said about rate limits."""

    def __init__(self, message: str, status: int = 0, limits: dict | None = None):
        super().__init__(message)
        self.status, self.limits = status, limits or {}


def openrouter_key() -> str:
    """Read at the moment of the call, because the Settings page can change the key."""
    return config.OPENROUTER_API_KEY or (config.CLAUDE_API_KEY if config.CLAUDE_API_KEY.startswith("sk-or-") else "")


async def generate(provider: str, mood: str, bpm: int, variation: int = 0, *, allow_paid: bool = False) -> dict:
    """One instrumental track. allow_paid: the setting "allow paid music"; without it nothing here can cost money."""
    if provider not in PROVIDERS:
        raise ValueError("Unknown music provider.")
    p, words = PROVIDERS[provider], music.prompt(mood, bpm, variation)
    if p["price"] and not allow_paid:
        raise ValueError("Paid music is switched off.")
    if config.DRY_RUN:
        data = await asyncio.to_thread(placeholder, bpm, variation)
        return {"data": data, "provider": music.DRY, "model": "none", "prompt": words, "cost": 0.0,
                "licence": "Placeholder made by this app without AI. Never used in a live video."}
    if provider == "local-acestep":
        data, cost, licence = await _local(p["model"], words, bpm), 0.0, "Made on this computer with ACE-Step 1.5 (MIT licence, commercial use allowed)."
    else:
        data, cost = await _lyria(p["model"], words, p["price"])
        licence = LYRIA_LICENCE
    return {"data": data, "provider": provider, "model": p["model"], "prompt": words, "cost": cost, "licence": licence}


# ---- Lyria through OpenRouter ----
def _limits(res: httpx.Response) -> dict:
    return {k: v for k, v in res.headers.items() if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"}


def _error(error, status: int, limits: dict) -> Failed:
    error = error if isinstance(error, dict) else {"message": str(error)}
    status = error.get("code") if isinstance(error.get("code"), int) else status
    text = f"OpenRouter answered with error {status}: {str(error.get('message') or 'no reason given')[:300]}"
    if status == 429:
        text += " This is a rate limit: try again later."
    return Failed(text, status, limits)


def _decode(pieces: list[str]) -> bytes:
    """The sound arrives as base64 in pieces: either one text cut into parts, or every part complete in itself."""
    try:
        if any("=" in p for p in pieces[:-1]):
            return b"".join(base64.b64decode(p, validate=True) for p in pieces)
        return base64.b64decode("".join(pieces), validate=True)
    except binascii.Error as err:
        raise Failed("OpenRouter sent a damaged sound file.") from err


async def _lyria(model: str, words: str, price: float) -> tuple[bytes, float]:
    key = openrouter_key()
    if not key:
        raise ValueError("Add OPENROUTER_API_KEY first.")
    # max_price: OpenRouter refuses the request instead of using an endpoint that costs more.
    body = {"model": model, "messages": [{"role": "user", "content": words}], "modalities": ["text", "audio"], "stream": True,
            "usage": {"include": True}, "provider": {"max_price": {"prompt": 0, "completion": 0, "request": price}}}
    pieces, cost, limits = [], None, {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=20)) as client:
            async with client.stream("POST", OPENROUTER, json=body, headers={"Authorization": f"Bearer {key}"}) as res:
                limits = _limits(res)
                if res.status_code >= 400:
                    raw = await res.aread()
                    try:
                        error = json.loads(raw).get("error", {})
                    except (ValueError, AttributeError):
                        error = {"message": res.reason_phrase}
                    raise _error(error, res.status_code, limits)
                async for line in res.aiter_lines():
                    if not line.startswith("data:") or (text := line[5:].strip()) == "[DONE]":
                        continue
                    chunk = json.loads(text)
                    if chunk.get("error"):
                        raise _error(chunk["error"], res.status_code, limits)
                    if (use := chunk.get("usage")) and use.get("cost") is not None:
                        cost = float(use["cost"])
                    for choice in chunk.get("choices") or []:
                        sound = (choice.get("delta") or choice.get("message") or {}).get("audio") or {}
                        if sound.get("data"):
                            pieces.append(sound["data"])
    except httpx.HTTPError as err:
        raise Failed(f"OpenRouter could not be reached ({type(err).__name__}).") from err
    except json.JSONDecodeError as err:
        raise Failed("OpenRouter sent an answer the app cannot read.") from err
    if not pieces:
        raise Failed("OpenRouter answered without any music.", 200, limits)
    return _decode(pieces), price if cost is None else cost


# ---- ACE-Step on this computer ----
async def local_ready() -> bool:
    """The local provider is shown only while its server answers."""
    try:
        async with httpx.AsyncClient(timeout=1) as client:
            return (await client.get(f"{LOCAL}/health")).status_code == 200
    except httpx.HTTPError:
        return False


async def _local(model: str, words: str, bpm: int, wait: float = 600) -> bytes:
    # Written from the server's documentation, not tried yet: the documentation names no switch for "no vocals".
    body = {"prompt": words, "lyrics": "[Instrumental]", "bpm": bpm, "audio_duration": 32, "audio_format": "mp3", "batch_size": 1, "model": model}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.post(f"{LOCAL}/release_task", json=body)
            res.raise_for_status()
            task, end = res.json()["data"]["task_id"], time.monotonic() + wait
            while time.monotonic() < end:
                res = await client.post(f"{LOCAL}/query_result", json={"task_id_list": [task]})
                res.raise_for_status()
                row = res.json()["data"][0]
                if row["status"] == 2:
                    raise Failed("ACE-Step could not make the track.")
                if row["status"] == 1:
                    file = json.loads(row["result"])[0]["file"]
                    if not file.startswith("/v1/audio?"):
                        raise Failed("ACE-Step named an unexpected file.")
                    res = await client.get(LOCAL + file)
                    res.raise_for_status()
                    return res.content
                await asyncio.sleep(2)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, json.JSONDecodeError) as err:
        raise Failed(f"ACE-Step on this computer did not answer as expected ({type(err).__name__}).") from err
    raise Failed("ACE-Step needed too long.")


# ---- dry run ----
def placeholder(bpm: int, variation: int = 0, seconds: int = 32, rate: int = 12000) -> bytes:
    """A free stand-in: four soft chords, one per bar, as a WAV file."""
    bar, base = 240 / bpm, 196 * 2 ** (variation % 5 / 12)
    chords = [[base * 2 ** (n / 12) for n in notes] for notes in ((0, 4, 7), (9, 12, 16), (5, 9, 12), (7, 11, 14))]
    samples = bytearray()
    for i in range(seconds * rate):
        t = i / rate
        env = math.exp(-2.0 * (t % bar)) * min((t % bar) * 50, 1)
        samples += struct.pack("<h", int(5000 * env * sum(math.sin(2 * math.pi * f * t) for f in chords[int(t / bar) % 4])))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(samples))
    return out.getvalue()
