"""Voiceover: Gemini text-to-speech, one call per line, one fixed voice (config.TTS_VOICE). In dry run, or without a
Google key, a local stub makes a quiet blip per word with a realistic length, so timing and captions can be checked
for free. Every file is a 16-bit mono WAV."""
import base64
import math
import re
import struct
import wave
from pathlib import Path

import httpx

from . import config

API = "https://generativelanguage.googleapis.com/v1beta"
STUB_RATE = 24000


async def speak(text: str, out: Path, style: str, chars_per_second: float = 15.0) -> float:
    """Write the spoken line to out (WAV). Returns the cost in US dollars (0 for the stub)."""
    if not config.live_media():
        stub(text, out, chars_per_second)
        return 0.0
    # Live test (2026-12-22): with the style written before the line, the model read the style aloud (in English) or
    # changed the words. The plain line is spoken exactly, so "none" is the default and the voice carries the tone.
    words = f"{style.strip().rstrip('.')}. Read only the following line aloud, nothing else:\n{text}" \
        if config.TTS_STYLE_MODE == "prefix" else text
    body = {"contents": [{"role": "user", "parts": [{"text": words}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": config.TTS_VOICE}}}}}
    if config.TTS_STYLE_MODE == "system":
        body["systemInstruction"] = {"parts": [{"text": style}]}
    async with httpx.AsyncClient(timeout=120) as client:
        res = await client.post(f"{API}/models/{config.TTS_MODEL}:generateContent", json=body,
                                headers={"x-goog-api-key": config.GEMINI_API_KEY})
    if res.status_code >= 400:
        try:
            reason = res.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            reason = res.reason_phrase
        raise ValueError(f"Google voice answered with error {res.status_code}: {reason[:300]}")
    parts = (res.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    audio = next((p.get("inlineData") or p.get("inline_data") for p in parts if p.get("inlineData") or p.get("inline_data")), None)
    if not audio:
        raise ValueError("Google returned no voice. It may have refused the line. Change the line and try again.")
    rate = int(m[1]) if (m := re.search(r"rate=(\d+)", audio.get("mimeType") or audio.get("mime_type") or "")) else 24000
    write_wav(out, base64.b64decode(audio["data"]), rate)
    return config.CALL_PRICES["tts"]


def write_wav(out: Path, pcm: bytes, rate: int) -> None:
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def stub(text: str, out: Path, chars_per_second: float = 15.0) -> None:
    """A free stand-in voice: one soft blip per word, as long as the line would take to say."""
    words = text.split() or ["…"]
    total = max(len(text.strip()) / chars_per_second, 0.4)
    weights = [len(w) + 1 for w in words]
    samples = bytearray()
    for word, weight in zip(words, weights):
        n = int(total * weight / sum(weights) * STUB_RATE)
        tone = int(n * 0.6)
        pitch = 330 + 40 * (len(word) % 4)
        for i in range(n):
            env = math.sin(math.pi * i / tone) if i < tone else 0.0
            samples += struct.pack("<h", int(6000 * env * math.sin(2 * math.pi * pitch * i / STUB_RATE)))
    write_wav(out, bytes(samples), STUB_RATE)
