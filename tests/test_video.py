import base64
import json
import re
import sqlite3
import subprocess
import time

import httpx
import imageio_ffmpeg
import pytest
from PIL import Image

from app import __main__ as launcher
from app import ai, bots, config, db, flows, media
from tests.test_app import E, H, client, decide, post, run, store, wait  # noqa: F401
from workspaces.engraving import ideas


@pytest.fixture
def jpg(tmp_path):
    Image.new("RGB", (300, 300), "brown").save(tmp_path / "p.jpg")
    return (tmp_path / "p.jpg").read_bytes()


def raw(c, path, data, code=200):
    r = c.post(f"/api/ws/{E}/{path}", content=data, headers=H)
    assert r.status_code == code, r.text
    return r.json()


def make(c, how, theme="Couples"):
    post(c, f"ws/{E}/profile", {"name": "Innen & Außen", "offer": "Straps", "question": "What would yours say?"})
    return run(c, "videos", how=how, theme=theme, sku="STRAP-01")


def redo(c, rid):
    post(c, f"ws/{E}/runs/{rid}/decision", {"approve": False, "redo": True})
    return wait(c, rid)


def facts(name):
    """(seconds, right size, has sound)"""
    path = store().files / name
    text = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-i", str(path)], capture_output=True, text=True).stderr
    seconds, sound = media.probe(path)
    return round(seconds), bool(re.search(r"720x1280", text)), sound


def test_needs_business_name_and_can_continue(client):
    r = run(client, "videos", how="Moving photo", theme="Couples", sku="STRAP-01")
    assert r["status"] == "blocked"
    post(client, f"ws/{E}/profile", {"name": "Shop", "offer": "Straps"})
    post(client, f"ws/{E}/runs/{r['id']}/retry", {})
    assert wait(client, r["id"])["steps"]["ok_idea"]["status"] == "waiting"
    post(client, f"ws/{E}/runs/{r['id']}/retry", {}, 409)


def test_google_flow_way_is_gone():
    from workspaces.engraving import video
    how = next(i for i in video.BOT["inputs"] if i["key"] == "how")
    assert how["options"] == ["Automatic AI video", "Moving photo"]
    assert "by_hand" not in video.BOT["steps"] and not any("by_hand" in e for e in video.BOT["edges"])
    assert all("Flow" not in n["label"] for n in video.BOT["nodes"])


def test_paid_way_counts_cost_and_respects_budget(client, monkeypatch, tmp_path, jpg):
    clip = tmp_path / "v.mp4"
    media._ffmpeg("-f", "lavfi", "-i", "testsrc=s=720x1280:d=2", str(clip))
    calls, checks, real = [], [], httpx.AsyncClient

    def google(request):
        body = json.loads(request.content)
        calls.append(body)
        assert request.headers["x-goog-api-key"] == "g"
        if "inlineData" in str(body):  # the picture check: the very first engraving picture has a third strap
            checks.append(1)
            seen = {"parts": "", "text": "still us", "possible": len(checks) != 1, "hands_ok": True, "problem": "three straps"}
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(seen)}]}}]})
        if "contents" in body:
            answer = dict(title="T", engraving="Still us", front_prompt="F", image_prompt="P", motion="M", voiceover="Für jeden Morgen",
                          lines="a\nb", caption="C")
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
                                             "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 400}})
        kind = body["response_format"]["type"]
        data = base64.b64encode(jpg if kind == "image" else clip.read_bytes()).decode()
        return httpx.Response(200, json={"usage": {"total_output_tokens": 46336}, "steps": [
            {"type": "thought"}, {"type": "model_output", "content": [{"type": kind, "data": data}]}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(google)))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    raw(client, "photos", jpg)
    r = make(client, "Automatic AI video")
    assert r["ctx"]["engraving"] == "Still us" and len(calls) == 1  # no picture before approval
    decide(client, r["id"], image_prompt="My prompt")
    r = wait(client, r["id"])
    pics = [x for x in calls if x.get("response_format", {}).get("type") == "image"]
    assert [p["input"][0]["text"][-9:] for p in pics[:2]] == ["My prompt"] * 2 and len(pics) == 3 and len(checks) == 3  # one automatic retry
    assert pics[2]["input"][0]["text"].endswith(" F") and len(pics[0]["input"]) == 2 and len(pics[2]["input"]) == 3
    board = r["steps"]["ok_image"]["output"]["board"]
    assert [(b["id"], b["attempts"], b["badges"][0][0]) for b in board] == [("front", 1, "ok"), ("engraving", 2, "ok")]
    post(client, f"ws/{E}/runs/{r['id']}/items/front/regenerate", {"payload": {"prompt": "F2"}})
    for _ in range(300):
        r = client.get(f"/api/ws/{E}/runs/{r['id']}").json()
        if not r["busy"]:
            break
        time.sleep(0.02)
    assert calls[-2]["input"][0]["text"].endswith(" F2") and r["ctx"]["pictures"]["front"]["prompt"] == "F2"
    decide(client, r["id"])
    r = wait(client, r["id"])
    assert calls[-1]["response_format"] == {"type": "video", "aspect_ratio": "9:16", "resolution": "720p", "duration": "4s"}  # as long as the spoken line
    spoken = calls[-1]["input"][1]["text"]
    lang = store().profile().get("language") or "Deutsch"
    assert f"strictly in {lang}" in json.dumps(calls[0], ensure_ascii=False)  # one language for everything viewers see
    assert spoken.startswith("<FIRST_FRAME> M") and f"speaks in {lang}" in spoken and '"Für jeden Morgen"' in spoken
    assert r["steps"]["ok_video"]["status"] == "waiting" and facts(r["ctx"]["video"]) == (6, True, True)
    assert abs(store().stats("videos")["cost"] - (4 * 0.0336 + 0.556 + 0.0045)) < 0.001

    # history: both pictures, the clip and the final video, with the prompt that made them
    made = client.get(f"/api/ws/{E}/history").json()["media"]
    assert sorted(m["kind"] for m in made) == ["clip"] + ["picture"] * 4 + ["video"]
    clip = next(m for m in made if m["kind"] == "clip")
    assert clip["prompt"] == spoken.removeprefix("<FIRST_FRAME> ") and clip["cost"] > 0.5 and "no trains" in clip["prompt"]

    # feedback becomes a lesson, and the next idea follows every lesson
    lesson = post(client, f"ws/{E}/media/{clip['file']}/feedback", {"rating": -1, "note": "Keine Zuggeräusche"})["lesson"]
    assert lesson["area"] == "video" and lesson["text"] == "Keine Zuggeräusche"  # the mock AI gives no lesson, so your words count
    post(client, f"ws/{E}/lessons", {"area": "picture", "text": "Always show his face"})
    assert [x["rating"] for x in client.get(f"/api/ws/{E}/history").json()["media"] if x["file"] == clip["file"]] == [-1]
    post(client, f"ws/{E}/bots/videos/settings", dict(paused=False, daily_runs=50, budget=0.75))
    before = len(calls)
    assert redo(client, r["id"])["status"] == "blocked" and len(calls) == before  # stopped before Google is called
    post(client, f"ws/{E}/bots/videos/settings", dict(paused=False, daily_runs=50, budget=5))
    make(client, "Automatic AI video")
    system = calls[-1]["systemInstruction"]["parts"][0]["text"]
    assert "Keine Zuggeräusche" in system and "Always show his face" in system


def test_a_list_of_lines_is_accepted():
    assert ai.parse('{"title": "T", "lines": ["a", " b ", ""]}', ("title", "lines")) == {"title": "T", "lines": "a\nb"}
    assert ai.parse('{"title": "T", "lines": []}', ("title", "lines")) is None
    assert ai.parse('{"title": "T", "lines": [1, 2]}', ("title", "lines")) is None


def test_claude_through_openrouter_writes_first_and_gemini_is_the_backup(client, monkeypatch):
    seen, real, broken = [], httpx.AsyncClient, []
    answer = json.dumps(dict(title="T", engraving="E", front_prompt="F", image_prompt="P", motion="M", voiceover="V", lines=["a", "b"], caption="C"))

    def web(request):
        seen.append(request.url.host)
        if request.url.host == "openrouter.ai":
            assert request.headers["authorization"] == "Bearer sk-or-x"
            assert json.loads(request.content)["model"] == "anthropic/claude-sonnet-5.5"
            if broken:
                return httpx.Response(402, json={"error": {"message": "No credit"}})
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}],
                                             "usage": {"prompt_tokens": 1000, "completion_tokens": 1000}})
        assert "sk-or-x" not in str(request.headers)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": answer}]}}],
                                         "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 1000}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(web)))
    for key, value in dict(CLAUDE_API_KEY="sk-or-x", GEMINI_API_KEY="g", TEXT_AI="claude", DRY_RUN=False,
                           OPENROUTER_MODEL="anthropic/claude-sonnet-5.5", GEMINI_TEXT_MODEL="gemini-3.8-flash").items():
        monkeypatch.setattr(config, key, value)
    r = make(client, "Automatic AI video")
    assert r["ctx"]["lines"] == "a\nb" and seen == ["openrouter.ai"]
    assert abs(store().stats("videos")["cost"] - 0.012) < 1e-6
    broken.append(1)
    assert make(client, "Automatic AI video")["steps"]["ok_idea"]["status"] == "waiting"
    assert seen[1:] == ["openrouter.ai", "generativelanguage.googleapis.com"]
    assert abs(store().stats("videos")["cost"] - 0.021) < 1e-6  # booked at the price of the backup
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    assert "No credit" in make(client, "Automatic AI video")["steps"]["idea"]["output"]["Error"]


def test_a_cut_off_answer_is_asked_for_again(client, monkeypatch):
    good = json.dumps(dict(title="T", engraving="E", front_prompt="F", image_prompt="P", motion="M", voiceover="V", lines="a", caption="C"))
    asked, real, answers = [], httpx.AsyncClient, [good[:60], good, good[:60], good[:60]]

    def web(request):
        asked.append(json.loads(request.content)["max_tokens"])
        text = answers[len(asked) - 1]
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop" if text == good else "length", "message": {"content": text}}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(web)))
    monkeypatch.setattr(config, "CLAUDE_API_KEY", "sk-or-x")
    assert make(client, "Moving photo")["steps"]["ok_idea"]["status"] == "waiting" and asked == [16000, 16000]
    assert "twice" in make(client, "Moving photo")["steps"]["idea"]["output"]["Error"] and len(asked) == 4


def test_order_of_the_writing_models(monkeypatch):
    fixed = dict(DRY_RUN=False, GEMINI_TEXT_MODEL="G", CLAUDE_MODEL="C", OPENROUTER_MODEL="O")
    for router, claude, gemini, choice, order in (("sk-or-1", "c", "g", "claude", "OG"), ("sk-or-1", "", "g", "gemini", "GO"),
                                                  ("sk-ant-1", "c", "g", "claude", "CG"), ("", "", "g", "claude", "G"), ("", "", "", "claude", "")):
        for key, value in dict(fixed, CLAUDE_API_KEY=router, ANTHROPIC_API_KEY=claude, GEMINI_API_KEY=gemini, TEXT_AI=choice).items():
            monkeypatch.setattr(config, key, value)
        assert "".join(m for _, m in config.text_models()) == order and config.text_model() == order[:1]


def test_google_error_is_shown_and_not_charged(client, monkeypatch):
    r, real = make(client, "Automatic AI video"), httpx.AsyncClient
    answer = httpx.Response(429, json={"error": {"message": "Quota reached"}})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(lambda _: answer)))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    decide(client, r["id"])
    r = wait(client, r["id"])
    assert "Quota reached" in r["steps"]["image"]["output"]["Error"] and store().stats("videos")["cost"] == 0


def test_moving_photo_without_key(client):
    r = make(client, "Moving photo", "Long distance")
    assert r["ctx"]["title"] == "Two time zones"
    for _ in range(2):
        decide(client, r["id"])
        r = wait(client, r["id"])
    assert facts(r["ctx"]["video"]) == (10, True, True) and store().stats("videos")["cost"] == 0


def test_manager_can_start_a_video(client):
    r = run(client, "manager", task="Make a romantic video")
    assert wait(client, r["ctx"]["child"])["bot"] == "videos"


def test_ideas_fit_the_product():
    for i in ideas.IDEAS:
        assert len(i["engraving"]) <= 18 and f'"{i["engraving"]}"' in i["image_prompt"] and len(i["lines"].splitlines()) == 3


def test_photos_are_checked(client, jpg):
    raw(client, "photos", b"<svg onload=alert(1)>", 422)
    name = raw(client, "photos", jpg)["name"]
    assert client.get(f"/api/ws/{E}/files/photos/{name}").status_code == 200
    for bad in ("../engraving.db", "..%2fengraving.db", "photos/..%2f..%2f_system.db"):
        assert client.get(f"/api/ws/{E}/files/{bad}").status_code == 404
    tools = flows.Tools(bots.ALL[E], bots.ALL[E].bot("videos"), 1)
    assert len(tools.photos()) == 1
    raw(client, f"photos/{name}/switch", b"")
    assert tools.photos() == [] and len(store().photos()) == 1
    name = name.removeprefix("main-")
    raw(client, f"photos/{name}/remove", b"")
    assert store().photos() == []


def test_own_start_waits_until_due(client):
    assert store().due("videos", 1)
    make(client, "Moving photo")
    assert not store().due("videos", 1)  # one is still waiting for you


def test_old_data_and_env_are_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("CREATE TABLE outbox (id INTEGER PRIMARY KEY, run_id, bot, channel, title, body, done DEFAULT 0, created)")
    con.close()
    db.Store("old").add_outbox(1, "a", "b", "c", "d", "e.mp4")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env.example").write_text("# x\nA=1\nGEMINI_API_KEY=\n")
    (tmp_path / ".env").write_text("A=secret")
    launcher.prepare_env()
    launcher.prepare_env()
    assert (tmp_path / ".env").read_text() == "A=secret\nGEMINI_API_KEY=\n"
    assert ai.parse('{"a": {"b": "x"}}', ("a",)) is None
