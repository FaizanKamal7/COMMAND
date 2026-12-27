"""Voiceover: Gemini text-to-speech, one call per line, one fixed voice (config.TTS_VOICE). In dry run, or without a
Google key, a local stub makes a quiet blip per word with a realistic length, so timing and captions can be checked
for free. Every file is a 16-bit mono WAV."""
import array
import base64
import io
import math
import re
import struct
import sys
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
    pcm, rate = pcm_of(base64.b64decode(audio["data"]), rate)
    write_wav(out, tidy(pcm, rate), rate)
    return config.CALL_PRICES["tts"]


# ---- clean beginnings and ends ----
STEP = 0.01  # seconds; the sound is looked at in steps this long


def pcm_of(data: bytes, rate: int) -> tuple[bytes, int]:
    """The plain samples. An answer that is a whole WAV file has a header and sometimes notes after the sound; played as sound,
    both are clicks."""
    if data[:4] != b"RIFF":
        return data, rate
    try:
        with wave.open(io.BytesIO(data)) as w:
            if (w.getnchannels(), w.getsampwidth()) != (1, 2):
                raise ValueError("The voice came in a sound format this app does not know. Try again.")
            return w.readframes(w.getnframes()), w.getframerate()
    except (wave.Error, EOFError) as err:
        raise ValueError("The voice file is damaged. Try again.") from err


def _samples(pcm: bytes) -> array.array:
    out = array.array("h", pcm[:len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        out.byteswap()
    return out


def _bytes(samples: array.array) -> bytes:
    if sys.byteorder == "big":
        samples = samples[:]
        samples.byteswap()
    return samples.tobytes()


def _levels(samples: array.array, rate: int) -> list[float]:
    n = max(1, int(rate * STEP))
    return [math.sqrt(sum(x * x for x in part) / len(part)) for i in range(0, len(samples), n) if (part := samples[i:i + n])]


def spoken_part(samples: array.array, rate: int, floor: float = 0.02) -> tuple[float, float] | None:
    """(start, end) of the speech in seconds. A short noise that stands alone after or before it, such as a click, is not speech.
    floor: how loud speech is at least, as a share of the loudest moment. None: nothing is said."""
    levels = _levels(samples, rate)
    top = max(levels, default=0)
    if top < 100:  # about -50 dB: silence
        return None
    runs: list[list[int]] = []
    for i, level in enumerate(levels):
        if level < top * floor:
            continue
        if runs and i - runs[-1][1] <= 0.15 / STEP:  # a closed consonant or a short breath does not end the speech
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1])
    click = lambda r: r[1] - r[0] <= 0.12 / STEP  # noqa: E731
    while len(runs) > 1 and click(runs[-1]):
        runs.pop()
    while len(runs) > 1 and click(runs[0]):
        runs.pop(0)
    return runs[0][0] * STEP, min(runs[-1][1] * STEP, len(samples) / rate)


def tidy(pcm: bytes, rate: int) -> bytes:
    """Cut clicks and long silence off both ends, fade in and out, and end in real silence, so that no line stops with a click."""
    samples = _samples(pcm)
    part = spoken_part(samples, rate)
    if not part:
        return pcm[:len(pcm) // 2 * 2]
    out = samples[int(max(part[0] - 0.05, 0) * rate):int((part[1] + 0.08) * rate)]
    for i in range(min(int(rate * 0.005), len(out))):
        out[i] = int(out[i] * i / (rate * 0.005))
    fade = min(int(rate * 0.05), len(out))
    for i in range(fade):
        out[-1 - i] = int(out[-1 - i] * i / fade)
    out.extend([0] * int(rate * 0.05))
    return _bytes(out)


def _read(path: Path) -> tuple[array.array, int]:
    with wave.open(str(path), "rb") as w:
        return _samples(w.readframes(w.getnframes())), w.getframerate()


def from_clip(clip: Path, out: Path, like: Path | None = None) -> dict | None:
    """Write what a person says in a clip to out (WAV), as loud as the voice file `like`. Returns {"begin", "seconds", "cut"}: where
    the file starts in the clip, its length, and whether the clip ends in the middle of the speech. None: nobody speaks."""
    from . import editor, media
    if not media.probe(clip)[1]:
        return None
    editor._run(["-i", str(clip), "-vn", "-ac", "1", "-ar", str(STUB_RATE), "-c:a", "pcm_s16le", str(out)])
    samples, rate = _read(out)
    part = spoken_part(samples, rate, 0.06)  # there is room noise in a clip
    if not part or part[1] - part[0] < 0.5:
        return None
    # The line starts 0.1 s after its picture (recipe), so the file cannot start earlier than that in the clip.
    begin, length = round(max(part[0] - 0.05, 0.1), 2), len(samples) / rate
    voice = samples[int(begin * rate):int((part[1] + 0.12) * rate)]
    if like:
        rms = lambda s: math.sqrt(sum(x * x for x in s) / max(len(s), 1))  # noqa: E731
        gain = min(max(rms(_read(like)[0]) / max(rms(voice), 1), 0.25), 4, 31000 / max(max(voice), -min(voice), 1))
        voice = array.array("h", (int(x * gain) for x in voice))
    ramp = min(int(rate * 0.05), len(voice))
    for i in range(ramp):
        voice[-1 - i] = int(voice[-1 - i] * i / ramp)
    for i in range(min(int(rate * 0.005), len(voice))):
        voice[i] = int(voice[i] * i / (rate * 0.005))
    voice.extend([0] * int(rate * 0.05))
    write_wav(out, _bytes(voice), rate)
    return {"begin": begin, "seconds": round(seconds(out), 3), "cut": length - part[1] < 0.06}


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
