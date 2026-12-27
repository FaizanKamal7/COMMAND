"""The music library and its providers. No test here talks to a real service."""
import asyncio
import base64
import json
import re

import httpx
import pytest

from app import config, editor, music, timeline
from app import music_providers as mp

REAL = httpx.AsyncClient


@pytest.fixture(scope="module")
def wav():
    return mp.placeholder(90)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")


def serve(monkeypatch, handler):
    """Every request goes to handler; returns the list of requests."""
    seen = []

    def answer(request):
        seen.append(request)
        return handler(request)
    monkeypatch.setattr(mp.httpx, "AsyncClient", lambda **kw: REAL(**{**kw, "transport": httpx.MockTransport(answer)}))
    return seen


def sse(*chunks):
    return httpx.Response(200, text=": wait\n\n" + "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n")


def sound(data):
    return {"choices": [{"delta": {"audio": {"data": data}}}]}


def make(provider=mp.DEFAULT, **kw):
    return asyncio.run(mp.generate(provider, "warm", 90, **kw))


def rms(path, start, seconds):
    log = editor._run(["-ss", str(start), "-t", str(seconds), "-i", str(path), "-af", "volumedetect", "-f", "null", "-"])
    return float(re.search(r"mean_volume: (-?[\d.]+)", log)[1])


def test_prompts_are_instrumental_and_fixed():
    for mood in music.MOODS:
        assert music.prompt(mood, 90).startswith("Instrumental only, no vocals")
    with pytest.raises(ValueError):
        music.prompt("like a famous band", 90)


def test_free_lyria_is_the_default_and_capped_at_zero(live, monkeypatch, wav):
    text = base64.b64encode(wav).decode()
    seen = serve(monkeypatch, lambda r: sse(sound(text[:1001]), sound(text[1001:]), {"choices": [], "usage": {"cost": 0}}))
    made = make()
    body = json.loads(seen[0].content)
    assert made["data"] == wav and made["cost"] == 0
    assert body["model"] == "google/lyria-3-clip-preview:free" and body["stream"] and body["modalities"] == ["text", "audio"]
    assert body["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
    assert "SynthID" in made["licence"]


def test_pieces_that_are_complete_in_themselves(live, monkeypatch, wav):
    parts = [base64.b64encode(p).decode() for p in (wav[:1000], wav[1000:2000], wav[2000:])]
    serve(monkeypatch, lambda r: sse(*map(sound, parts)))
    assert make()["data"] == wav


def test_paid_music_needs_the_setting(live, monkeypatch, wav):
    seen = serve(monkeypatch, lambda r: sse(sound(base64.b64encode(wav).decode()), {"usage": {"cost": 0.04}}))
    with pytest.raises(ValueError, match="switched off"):
        make("openrouter-lyria")
    assert not seen
    assert make("openrouter-lyria", allow_paid=True)["cost"] == 0.04


def test_errors_are_explained(live, monkeypatch):
    serve(monkeypatch, lambda r: httpx.Response(429, json={"error": {"code": 429, "message": "Rate limit exceeded"}},
                                                headers={"X-RateLimit-Limit": "50"}))
    with pytest.raises(mp.Failed, match="rate limit") as err:
        make()
    assert err.value.status == 429 and err.value.limits["x-ratelimit-limit"] == "50"
    serve(monkeypatch, lambda r: sse({"error": {"code": 502, "message": "upstream"}}))
    with pytest.raises(mp.Failed, match="502"):
        make()
    serve(monkeypatch, lambda r: sse({"choices": [{"delta": {"content": "words only"}}]}))
    with pytest.raises(mp.Failed, match="without any music"):
        make()


def test_key_order(monkeypatch):
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    monkeypatch.setattr(config, "CLAUDE_API_KEY", "sk-ant-x")
    assert mp.openrouter_key() == ""
    monkeypatch.setattr(config, "CLAUDE_API_KEY", "sk-or-x")
    assert mp.openrouter_key() == "sk-or-x"
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-y")
    assert mp.openrouter_key() == "sk-or-y"


def test_dry_run_calls_nobody(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    seen = serve(monkeypatch, lambda r: httpx.Response(500))
    made = make()
    assert made["provider"] == music.DRY and made["cost"] == 0 and not seen


def test_local_acestep(live, monkeypatch, wav):
    row = {"task_id": "a", "status": 1, "result": json.dumps([{"file": "/v1/audio?path=x.mp3"}])}
    answers = {"/health": {}, "/release_task": {"data": {"task_id": "a"}}, "/query_result": {"data": [row]}}
    serve(monkeypatch, lambda r: httpx.Response(200, content=wav) if r.url.path == "/v1/audio" else httpx.Response(200, json=answers[r.url.path]))
    assert asyncio.run(mp.local_ready()) and make("local-acestep")["data"] == wav

    def offline(request):
        raise httpx.ConnectError("off")
    serve(monkeypatch, offline)
    assert not asyncio.run(mp.local_ready())


def test_upload_rules(tmp_path, wav):
    ok = dict(mood="warm", bpm=90, model=music.ACE_STEP)
    for bad in ({"model": "ACE Music v1"}, {"note": "made with MusicGen"}, {"note": "Stable Audio Open"}, {"note": "YuE"}, {"mood": "x"}, {"bpm": 5}):
        with pytest.raises(ValueError):
            music.upload(tmp_path, wav, **{**ok, **bad})
    for data in (b"#EXTM3U\nfile:///etc/passwd", b"RIFF\0\0\0\0WAVEbroken", mp.placeholder(90, seconds=5)):
        with pytest.raises(ValueError):
            music.upload(tmp_path, data, **ok)
    assert music.tracks(tmp_path) == [] and not list(music.folder(tmp_path).glob("*"))
    t = music.upload(tmp_path, wav, **ok, note="My first track")
    assert t["kept"] and t["seconds"] == pytest.approx(30.5, abs=.1) and t["cost"] == 0
    assert (tmp_path / t["file"]).is_file() and (tmp_path / "music" / t["id"] / "original.wav").read_bytes() == wav
    assert music._loudness(tmp_path / t["file"]) == pytest.approx(music.LUFS, abs=1)


def test_pick_keep_and_remove(tmp_path, wav):
    a = music.upload(tmp_path, wav, mood="warm", bpm=90, model=music.ACE_STEP)
    dry = music.add(tmp_path, wav, mood="funny", bpm=90, provider=music.DRY, model="none", licence="")
    assert music.pick(tmp_path, "funny", live=False) is None  # not kept yet
    music.keep(tmp_path, dry["id"])
    assert music.pick(tmp_path, "funny", live=False)["id"] == dry["id"]
    assert music.pick(tmp_path, "funny", live=True) is None  # never a placeholder in a live video
    b = music.upload(tmp_path, wav, mood="warm", bpm=90, model=music.ACE_STEP)
    first = music.pick(tmp_path, "warm", live=True)["id"]
    music.used(tmp_path, first)
    assert {first, music.pick(tmp_path, "warm", live=True)["id"]} == {a["id"], b["id"]}
    music.remove(tmp_path, a["id"])
    assert a["id"] not in {t["id"] for t in music.tracks(tmp_path)}
    for bad in ("../warm", a["id"]):
        with pytest.raises(LookupError):
            music.remove(tmp_path, bad)


def level(keys, frame):
    for a, b in zip(keys, keys[1:]):
        if a["frame"] <= frame <= b["frame"]:
            return a["db"] + (b["db"] - a["db"]) * (frame - a["frame"]) / (b["frame"] - a["frame"])
    return keys[-1]["db"]


def test_levels_in_a_video(tmp_path):
    voices = [timeline.sound("v1", "voice", 30, "v.wav", frames=90), timeline.sound("v2", "voice", 240, "v.wav", frames=300)]
    [m] = music.items({"file": "music/warm-00000000/track.wav"}, voices, 660, 600)
    at = lambda f: m["volume"] + level(m["keyframes"], f)  # noqa: E731
    assert (at(70), at(180), at(400), at(580), at(630)) == (-24, -18, -24, -18, -12)
    assert m["loop"] and m["frames"] == 660 and m["track"] == "music"
    # a voice line that runs up to the end card
    [m] = music.items({"file": "x"}, [timeline.sound("v", "voice", 500, "v.wav", frames=100)], 660, 600)
    assert m["volume"] + level(m["keyframes"], 590) == -24 and m["volume"] + level(m["keyframes"], 640) == -12
    with pytest.raises(ValueError):
        music.items({"file": "x"}, [timeline.sound("v", "voice", 0, "v.wav")], 660, 600)


def test_the_loop_has_no_gap(tmp_path):
    """A steady tone must stay steady where the track starts again."""
    src = tmp_path / "tone.wav"
    editor._run(["-f", "lavfi", "-i", "anoisesrc=c=pink:r=48000:a=0.3:seed=1", "-t", "24", str(src)])
    t = music.upload(tmp_path, src.read_bytes(), mood="cosy", bpm=80, model=music.ACE_STEP)
    twice = tmp_path / "twice.wav"
    editor._run(["-stream_loop", "1", "-i", str(tmp_path / t["file"]), str(twice)])
    usual, seam = rms(twice, 5, 2), rms(twice, t["seconds"] - .2, .4)
    assert abs(usual - seam) < 1.5
