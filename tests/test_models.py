"""Video models: prices, lengths, the three services (all stubbed), jobs that survive a restart, keys, comparisons, room sound."""
import json
import os
import re
import stat
import time

import httpx
import pytest
from PIL import Image

from app import bots, config, editor, flows, keys, media, prices, providers, timeline, vault
from tests.test_app import E, H, client, post, store  # noqa: F401
from workspaces.engraving import video
from workspaces.engraving.styles.story_gift import recipe

SKUS = {"with": "duration_seconds_with_audio", "without": "duration_seconds_without_audio"}


def by_id(needed=4, resolution="720p", audio=False):
    return {o["id"]: o for o in prices.options(needed, resolution, audio)}


@pytest.fixture
def picture(tmp_path):
    Image.new("RGB", (72, 128), "brown").save(tmp_path / "in.jpg")
    return tmp_path / "in.jpg"


@pytest.fixture(scope="module")
def clip_bytes(tmp_path_factory):
    out = tmp_path_factory.mktemp("clip") / "c.mp4"
    media._ffmpeg("-f", "lavfi", "-i", "testsrc=s=720x1280:d=4", "-f", "lavfi", "-i", "sine=d=4", "-shortest", str(out))
    return out.read_bytes()


class Router:
    """A stand-in for openrouter.ai. fail: what goes wrong once."""

    def __init__(self, clip, cost=0.121):
        self.clip, self.cost, self.sent, self.polls, self.fail, self.status = clip, cost, [], 0, "", "completed"

    def __call__(self, request):
        assert request.url.host == "openrouter.ai" and request.headers["authorization"] == "Bearer sk-or-test"
        path = request.url.path
        if request.method == "POST":
            self.sent.append((json.loads(request.content), request.headers["idempotency-key"]))
            if self.fail == "refuse":
                return httpx.Response(402, json={"error": {"message": "No credits"}})
            return httpx.Response(202, json={"id": "job1", "polling_url": "https://evil.example/x", "status": "pending"})
        if path.endswith("/content"):
            return httpx.Response(200, content=self.clip)
        self.polls += 1
        if self.fail == "slow":
            return httpx.Response(200, json={"id": "job1", "status": "in_progress"})
        if self.polls == 1:
            return httpx.Response(200, json={"id": "job1", "status": "pending"})
        return httpx.Response(200, json={"id": "job1", "status": self.status, "usage": {"cost": self.cost}, "error": "blocked"})


def use(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(handler)))


def tools(run=1, bot="story_gift"):
    w = bots.ALL[E]
    return flows.Tools(w, w.bot(bot), run)


def go(coroutine):
    import asyncio
    return asyncio.run(coroutine)


# ---- prices ----
def test_prices_per_second_per_token_and_per_picture(client):
    o = by_id(4)
    assert o["google/veo-3.1-lite"]["cost"] == pytest.approx(0.12)
    assert o["x-ai/grok-imagine-video-1.5-lite"]["cost"] == pytest.approx(4 * 0.03 + 0.01)  # and one cent for the picture
    assert o["bytedance/seedance-2.0-fast"]["cost"] == pytest.approx(4 * 720 * 1280 * 24 / 1024 * 0.0000056, abs=1e-4)  # tokens
    assert by_id(4, "480p")["bytedance/seedance-2.0-fast"]["per_second"] == pytest.approx(0.0538, abs=1e-4)  # OpenRouter's own number
    assert o["google/veo-3.1"]["cost"] == pytest.approx(0.80) and by_id(4, audio=True)["google/veo-3.1"]["cost"] == pytest.approx(1.60)
    assert by_id(4, "1080p")["google/veo-3.1-lite"]["cost"] == pytest.approx(0.20)
    assert o["google/gemini-omni-1.2-flash"]["cost"] == pytest.approx(o["gemini/" + config.VIDEO_MODEL]["cost"], abs=1e-3)
    assert [x["cost"] for x in prices.options(4, "720p")] == sorted(x["cost"] for x in prices.options(4, "720p"))
    assert {i for i, x in o.items() if x["label"].endswith("may refuse pictures of people")} == {i for i in o if "seedance" in i} != set()
    assert o["google/veo-3.1-lite"]["label"] == "$0.12 (4 s paid) Veo 3.1 Lite, 720p, $0.030/s"


def test_length_is_rounded_up_to_what_the_model_can_make(client):
    o = by_id(4.2)
    assert o["google/veo-3.1-lite"]["seconds"] == 6 and o["alibaba/wan-3.0"]["seconds"] == 5
    assert by_id(2.1)["bytedance/seedance-2.0"]["seconds"] == 4 and by_id(4.0)["google/veo-3.1"]["seconds"] == 4
    long = by_id(9.5)["google/veo-3.1"]
    assert long["seconds"] == 8 and long["short"] and "too short" in long["label"]


def test_fal_only_with_its_key_and_only_known_prices_are_offered(client, monkeypatch):
    assert config.FAL_MODEL not in by_id()
    monkeypatch.setattr(config, "FAL_KEY", "k" * 12)
    ltx = by_id(4)[config.FAL_MODEL]
    assert (ltx["resolution"], ltx["seconds"]) == ("1080p", 6)  # it has no 720p and nothing shorter
    odd = {**config.VIDEO_MODELS, "google/veo-3.1": {**config.VIDEO_MODELS["google/veo-3.1"], "pricing_skus": {"per_moon": "1"}},
           "alibaba/wan-3.0": {**config.VIDEO_MODELS["alibaba/wan-3.0"], "supported_aspect_ratios": ["16:9"]},
           "google/veo-3.1-fast": {**config.VIDEO_MODELS["google/veo-3.1-fast"], "supported_frame_images": None}}
    monkeypatch.setattr(prices, "_cache", lambda: {"models": odd})
    assert not {"google/veo-3.1", "alibaba/wan-3.0", "google/veo-3.1-fast"} & set(by_id())


def test_price_list_is_loaded_and_a_bad_one_changes_nothing(client, monkeypatch):
    listed = {**config.VIDEO_MODELS["google/veo-3.1-lite"], "id": "google/veo-3.1-lite", "pricing_skus": {"duration_seconds": "0.5"},
              "output_modalities": [{"supported_parameters": {"generate_audio": {}}}]}
    answers = [httpx.Response(200, json={"data": [listed, {"id": "other/model"}]}), httpx.Response(500), httpx.Response(200, json={"data": []})]
    use(monkeypatch, lambda r: answers.pop(0))
    assert prices.updated() is None
    post(client, "prices/refresh", {})
    assert by_id(4)["google/veo-3.1-lite"]["cost"] == pytest.approx(2.0) and prices.updated()
    post(client, "prices/refresh", {}, 409)
    post(client, "prices/refresh", {}, 409)
    assert by_id(4)["google/veo-3.1-lite"]["cost"] == pytest.approx(2.0)


# ---- OpenRouter ----
def live(monkeypatch, router):
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    use(monkeypatch, router)


def test_openrouter_clip_is_silent_and_booked_at_its_real_cost(client, monkeypatch, picture, clip_bytes, tmp_path):
    router = Router(clip_bytes)
    live(monkeypatch, router)
    offer, out = by_id(4)["google/veo-3.1-lite"], tmp_path / "o.mp4"
    made = go(tools().video(picture, "He laughs", offer, out, scene="S6"))
    body, _ = router.sent[0]
    assert {k: body[k] for k in ("model", "prompt", "duration", "resolution", "aspect_ratio", "generate_audio")} == dict(
        model="google/veo-3.1-lite", prompt="He laughs", duration=4, resolution="720p", aspect_ratio="9:16", generate_audio=False)
    frame = body["frame_images"][0]
    assert frame["frame_type"] == "first_frame" and frame["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert made["cost"] == 0.121 and not made["estimated"] and media.probe(out)[1] is False  # sound that came anyway is gone
    row = store().ledger()["rows"][0]
    assert (row["model"], row["cost"], row["kind"], row["scene"], row["estimated"]) == ("google/veo-3.1-lite", 0.121, "clip", "S6", 0)
    assert store().video_pending() == 0
    omni = by_id(4)["google/gemini-omni-1.2-flash"]
    go(tools().video(picture, "x", omni, out))
    assert "generate_audio" not in router.sent[-1][0]  # this model has no such switch
    go(tools(bot="videos").video(picture, "He speaks", by_id(4, audio=True)["google/veo-3.1-lite"], out, audio=True))
    assert router.sent[-1][0]["generate_audio"] is True and media.probe(out)[1] is True


def test_an_unfinished_clip_is_picked_up_and_not_paid_twice(client, monkeypatch, picture, clip_bytes, tmp_path):
    router = Router(clip_bytes)
    live(monkeypatch, router)
    monkeypatch.setattr(config, "VIDEO_WAIT", 0.05)
    router.fail = "slow"
    offer, out = by_id(4)["google/veo-3.1-lite"], tmp_path / "o.mp4"
    with pytest.raises(providers.Later):
        go(tools().video(picture, "p", offer, out, scene="S6"))
    assert store().video_pending() == pytest.approx(0.12) and store().video_spent() == 0
    assert tools().video_sent(picture, "p", offer, scene="S6") and not tools().video_sent(picture, "other", offer, scene="S6")
    assert tools().video_budget_left() == pytest.approx(config.VIDEO_MONTHLY_BUDGET_USD - 0.12)
    router.fail = ""
    go(tools().video(picture, "p", offer, out, scene="S6"))
    assert len(router.sent) == 1 and store().video_spent() == pytest.approx(0.121) and store().video_pending() == 0


def test_a_lost_connection_uses_the_same_number_again(client, monkeypatch, picture, clip_bytes, tmp_path):
    router, lost = Router(clip_bytes), [1]

    def web(request):
        if request.method == "POST" and lost:
            lost.pop()
            router(request)  # it did arrive
            raise httpx.ReadTimeout("gone")
        return router(request)

    live(monkeypatch, web)
    offer = by_id(4)["google/veo-3.1-lite"]
    with pytest.raises(providers.Later):
        go(tools().video(picture, "p", offer, tmp_path / "o.mp4"))
    go(tools().video(picture, "p", offer, tmp_path / "o.mp4"))
    assert len(router.sent) == 2 and router.sent[0][1] == router.sent[1][1] and len(store().ledger()["rows"]) == 1


def test_refused_and_failed_clips(client, monkeypatch, picture, clip_bytes, tmp_path):
    router = Router(clip_bytes)
    live(monkeypatch, router)
    offer, out = by_id(4)["google/veo-3.1-lite"], tmp_path / "o.mp4"
    router.fail = "refuse"
    with pytest.raises(ValueError, match="No credits"):
        go(tools().video(picture, "p", offer, out))
    assert store().video_pending() == 0 and store().video_spent() == 0
    router.fail, router.status = "", "failed"  # failed, but the service charged for it: that is booked too
    with pytest.raises(ValueError, match="made no clip"):
        go(tools().video(picture, "p", offer, out))
    assert store().video_spent() == pytest.approx(0.121) and store().video_pending() == 0 and not out.exists()
    post(client, f"ws/{E}/video-settings", {"budget": 0.2, "cost_mode": "lean"})
    sent = len(router.sent)
    with pytest.raises(flows.Blocked):
        go(tools().video(picture, "p", offer, out))
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    with pytest.raises(flows.Blocked, match="OPENROUTER_API_KEY"):
        go(tools().video(picture, "p", by_id(4)["google/veo-3.1-lite"], out))
    assert len(router.sent) == sent


def test_dry_run_never_calls_anyone(client, monkeypatch, picture, tmp_path):
    def nobody(request):
        raise AssertionError("a call was made in dry run")
    for name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "FAL_KEY"):
        monkeypatch.setattr(config, name, "sk-or-test")
    monkeypatch.setattr(config, "DRY_RUN", True)
    use(monkeypatch, nobody)
    for offer in prices.options(4, "720p"):
        assert go(tools().video(picture, "p", offer, tmp_path / "o.mp4"))["cost"] == 0
        assert round(media.probe(tmp_path / "o.mp4")[0]) == offer["seconds"]
    assert store().video_spent() == 0


# ---- fal ----
def test_fal_queue_books_an_estimate_and_keeps_the_key_at_home(client, monkeypatch, picture, clip_bytes, tmp_path):
    seen, base = [], "https://queue.fal.run/fal-ai/ltx-2.3/requests/r1"

    def web(request):
        seen.append(request)
        if request.url.host == "v3.fal.media":
            assert "authorization" not in request.headers
            return httpx.Response(200, content=clip_bytes)
        assert request.url.host == "queue.fal.run" and request.headers["authorization"] == "Key fal-key-1234"
        if request.method == "POST":
            return httpx.Response(200, json={"request_id": "r1", "status_url": base + "/status", "response_url": base})
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"video": {"url": "https://v3.fal.media/x.mp4"}})

    monkeypatch.setattr(config, "FAL_KEY", "fal-key-1234")
    use(monkeypatch, web)
    made = go(tools().video(picture, "p", by_id(4)[config.FAL_MODEL], tmp_path / "o.mp4"))
    body = json.loads(seen[0].content)
    assert body["duration"] == 6 and body["aspect_ratio"] == "9:16" and body["generate_audio"] is False
    assert made["cost"] == pytest.approx(0.36) and made["estimated"] and store().ledger()["by_kind"][0]["estimated"] == 1


# ---- the two styles ----
def test_story_clip_is_as_long_as_its_scene_plus_the_spare(client):
    scenes = {sid: {"vo_seconds": 2.0, "source": None} for sid in recipe.order()}
    scenes["S6"]["vo_seconds"] = 3.4
    ctx = {"cost_mode": "lean", "scenes": scenes, "variant": {}}
    length = next(r["seconds"] for r in recipe.timeline(ctx) if r["id"] == "S6")
    assert length == pytest.approx(3.7) and recipe.clip_needs(ctx, "S6") == pytest.approx(4.2)
    t = tools()
    assert recipe.offer(ctx, t, "S6")["seconds"] == 5  # Gemini Omni makes every whole second
    scenes["S6"]["model"] = "google/veo-3.1-lite"
    assert recipe.offer(ctx, t, "S6")["seconds"] == 6 and recipe.model_menu(ctx, t, "S6")["model"] == "google/veo-3.1-lite"
    scenes["S1"]["source"] = "S6"  # cold open: the opening shows the same clip from 1.5 s on
    opening = next(r["seconds"] for r in recipe.timeline(ctx) if r["id"] == "S1")
    assert recipe.clip_needs(ctx, "S6") == pytest.approx(max(4.2, 1.5 + opening))
    assert recipe.estimate(t, "stills_only") == 0.33 < recipe.estimate(t, "lean") < recipe.estimate(t, "full")


def test_single_take_length_follows_the_spoken_line_and_needs_sound(client):
    assert video.needed("") == 8 and video.needed("Kurz.") == 4 and video.needed("x" * 98) == pytest.approx(7.5) and video.needed("x" * 900) == 13
    t = tools(bot="videos")
    field = video.menu({"edits": {"voiceover": "x" * 70}}, t)
    assert field["value"] == "gemini/" + config.VIDEO_MODEL and "google/veo-3.1-lite" in field["options"]
    assert field["labels"]["google/veo-3.1-lite"].startswith("$0.30 (6 s paid) Veo 3.1 Lite, 720p, $0.050/s")  # the price with sound


def test_defaults_per_style_and_cost_mode(client, monkeypatch):
    m = client.get(f"/api/ws/{E}/models").json()
    assert set(m["slots"]) == {"single_take", "video", "full", "lean"} and m["slots"]["video"]["audio"] and m["free"] and all(s["model"].startswith("gemini/") for s in m["slots"].values())
    before = client.get(f"/api/ws/{E}/experiments").json()["styles_data"]["story_gift"]["estimate"]
    post(client, f"ws/{E}/models/default", dict(slot="lean", model="google/veo-3.1-lite", resolution="1080p"))
    assert tools().video_choice("lean") == {"model": "google/veo-3.1-lite", "resolution": "1080p"}
    assert tools().video_choice("full")["model"].startswith("gemini/")
    assert client.get(f"/api/ws/{E}/experiments").json()["styles_data"]["story_gift"]["estimate"] != before
    post(client, f"ws/{E}/models/default", dict(slot="lean", model="nobody/nothing", resolution="720p"), 409)
    post(client, f"ws/{E}/models/default", dict(slot="stills_only", model="google/veo-3.1", resolution="720p"), 404)


# ---- compare ----
def finished(client, cid):
    for _ in range(400):
        c = next(x for x in client.get(f"/api/ws/{E}/compare").json()["comparisons"] if x["id"] == cid)
        if all(r["status"] != "running" for r in c["results"]):
            return c
        time.sleep(0.05)
    raise AssertionError("the comparison did not finish")


def test_compare_models(client, monkeypatch, picture, clip_bytes):
    pic = client.post(f"/api/ws/{E}/compare/picture", content=picture.read_bytes(), headers=H).json()["file"]
    ask = dict(picture=pic, prompt="He laughs out loud", models=["google/veo-3.1-lite", "google/veo-3.1-fast"], seconds=4, resolution="720p",
               shown_cost=0.44)
    c = finished(client, post(client, f"ws/{E}/compare", ask)["id"])  # no key at all: placeholders
    assert [r["cost"] for r in c["results"]] == [0, 0] and all(r["file"] for r in c["results"]) and store().video_spent() == 0
    router = Router(clip_bytes)
    live(monkeypatch, router)
    post(client, f"ws/{E}/compare", {**ask, "shown_cost": 0.10}, 409)  # more expensive than what the page showed
    post(client, f"ws/{E}/compare", {**ask, "models": ["google/veo-3.1-lite"] * 2}, 409)
    post(client, f"ws/{E}/video-settings", {"budget": 0.3, "cost_mode": "lean"})
    post(client, f"ws/{E}/compare", ask, 409)  # one would fit in the budget, both do not
    assert not router.sent
    post(client, f"ws/{E}/video-settings", {"budget": 5, "cost_mode": "lean"})
    c = finished(client, post(client, f"ws/{E}/compare", ask)["id"])
    assert [r["cost"] for r in c["results"]] == [0.121, 0.121] and len(router.sent) == 2 and all("took" in r for r in c["results"])
    assert store().video_spent() == pytest.approx(0.242)
    router.status = "failed"
    c = finished(client, post(client, f"ws/{E}/compare", ask)["id"])
    assert all("made no clip" in r["error"] for r in c["results"])
    router.status = "completed"
    post(client, f"ws/{E}/compare/{c['id']}/0/retry", {})
    c = finished(client, c["id"])
    assert [r["status"] for r in c["results"]] == ["done", "failed"]
    post(client, f"ws/{E}/compare/{c['id']}/0/retry", {}, 409)
    store().update_result(c["id"], 1, status="running", start="an earlier start of the app")
    assert "Interrupted" in finished(client, c["id"])["results"][1]["error"]


# ---- keys ----
SECRET = "sk-or-v1-abcdefgh12345678"


def test_keys_are_encrypted_masked_and_used_at_once(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv(vault.MASTER, "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env-1234")
    post(client, "keys/OPENROUTER_API_KEY", {"value": SECRET}, 409)  # a server without a master key: refused, not stored in clear
    assert not keys.path().exists()
    (tmp_path / ".env").write_text(f"A=1\n{vault.MASTER}=\n")
    post(client, "keys/OPENROUTER_API_KEY", {"value": f"  {SECRET}\n"})
    assert config.OPENROUTER_API_KEY == SECRET
    text, env = keys.path().read_text(), (tmp_path / ".env").read_text()
    assert SECRET not in text and "abcdefgh" not in text and SECRET not in env and env.startswith("A=1\n") and env.count(vault.MASTER) == 1
    page = client.get("/api/keys").text
    assert SECRET not in page and "5678" in page and SECRET[:-4] not in page
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "from-env-1234")
    keys.apply()  # what happens at the next start
    assert config.OPENROUTER_API_KEY == SECRET
    if os.name == "nt":
        import subprocess
        rights = subprocess.run(["icacls", str(keys.path())], capture_output=True, text=True).stdout
        assert len(re.findall(r":\(", rights)) == 1 and os.environ["USERNAME"].lower() in rights.lower()
    else:
        assert stat.S_IMODE(keys.path().stat().st_mode) == 0o600
    monkeypatch.setenv(vault.MASTER, vault.new_master())  # another master key cannot open it; .env counts again
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "from-env-1234")
    keys.apply()
    assert config.OPENROUTER_API_KEY == "from-env-1234"
    post(client, "keys/OPENROUTER_API_KEY/remove", {})
    assert SECRET not in keys.path().read_text() and config.OPENROUTER_API_KEY == "from-env-1234"
    post(client, "keys/GEMINI_API_KEY", {"value": SECRET}, 404)
    post(client, "keys/FAL_KEY", {"value": "two words here"}, 409)


def test_a_key_typed_into_the_file_is_encrypted_at_the_next_start(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv(vault.MASTER, "")
    keys.path().write_text(f'OPENROUTER_API_KEY = "{SECRET}"\n')
    keys.apply()  # no master key and no .env to put one in: not used, and the page says why
    assert config.OPENROUTER_API_KEY == "" and vault.MASTER in client.get("/api/keys").json()["keys"][0]["problem"]
    (tmp_path / ".env").write_text("A=1\n")
    keys.apply()
    assert config.OPENROUTER_API_KEY == SECRET and SECRET not in keys.path().read_text()
    assert client.get("/api/keys").json()["keys"][0]["problem"] == ""


def test_test_key_button(client, monkeypatch):
    seen = []

    def web(request):
        seen.append((request.method, request.url.host))
        good = request.headers["authorization"].endswith("good-key-123")
        return httpx.Response(200, json={"data": {"limit_remaining": 4.5}}) if good else httpx.Response(401, json={"error": "x"})

    use(monkeypatch, web)
    post(client, "keys/FAL_KEY/test", {}, 409)  # nothing saved
    for name in keys.KEYS:
        monkeypatch.setattr(config, name, "good-key-123")
        assert "works" in post(client, f"keys/{name}/test", {})["message"]
        monkeypatch.setattr(config, name, "bad-key-1234")
        assert "does not accept" in post(client, f"keys/{name}/test", {}, 409)["detail"]
    assert {h for _, h in seen} == {"openrouter.ai", "api.fal.ai"} and {m for m, _ in seen} == {"GET"}


# ---- room sound ----
def test_room_sound_from_the_folder(client, tmp_path, picture):
    t, ctx = tools(), {}
    assert recipe.ambience(ctx, t) is None
    folder = store().files / "sfx" / "ambience"
    loud, quiet = folder / "cafe.wav", folder / "room.wav"
    for path, db in ((loud, 0), (quiet, -20)):
        editor._run(["-f", "lavfi", "-i", "sine=d=2:r=48000", "-af", f"volume={db}dB", str(path)])
    (folder / "readme.txt").write_text("x")
    assert recipe.ambience(ctx, t) in (loud, quiet) and ctx["ambience"].endswith(".wav")
    voice = store().files / "v.wav"
    editor._run(["-f", "lavfi", "-i", "sine=d=1:r=24000", "-ac", "1", str(voice)])
    still = store().files / "s.jpg"
    still.write_bytes(picture.read_bytes())
    args = dict(hook="", captions=recipe.captions() if recipe.STYLE else {}, card=recipe.card(), audio=recipe.spec()["audio"])

    def compose(ambience=None):
        return editor.compose([editor.Segment("still", still, 4.0)], [editor.Voice(1.0, voice, "Hallo")], store().files, **args, ambience=ambience)

    plain, tl = compose(), compose(loud)
    item = next(i for i in tl["items"] if i["id"] == "ambience")
    assert item["track"] == "ambient" and item["loop"] and item["frames"] == tl["canvas"]["frames"] and item["file"] == "sfx/ambience/cafe.wav"
    assert {k["db"] for k in item["keyframes"]} == {0, -6} and timeline.problems(tl) == []
    assert item["volume"] == pytest.approx(-30 - editor.loudness(loud), abs=0.06)
    assert compose(quiet)["items"][-1]["volume"] == pytest.approx(item["volume"] + 20, abs=0.3)  # a quiet file ends up equally loud
    assert [i for i in tl["items"] if i["id"] != "ambience"] == plain["items"]  # without a file nothing changes
    from app import render
    render.render(tl, store().files, tmp_path / "out.mp4", preview=True)
    assert media.probe(tmp_path / "out.mp4")[1]
