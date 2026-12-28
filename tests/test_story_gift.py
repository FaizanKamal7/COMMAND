"""story_gift: the dry-run end-to-end build of the example idea, plus the rules, the picker, the budget guard and storage."""
import json
import random
import re
import sqlite3
import time
from pathlib import Path

import pytest

from app import bots, config, db, editor, flows, media, vault
from tests.test_app import E, H, client, decide, post, store  # noqa: F401
from workspaces.engraving import catalog, compliance, experiments, realism
from workspaces.engraving.bots import STYLES

STYLE = STYLES["story_gift"]
EXAMPLE = json.loads((STYLE.folder / "example.json").read_text(encoding="utf-8"))
VARIANT = dict(angle="partner_funny", hook_type="question", engraving_tone="funny", occasion="none",
               cast_id="cast_couple_30s_01", product_id="stilvan_cognac_20")
PRODUCT = catalog.normal({"id": "stilvan_cognac_20", "name": "Cognac", "fit": "20 mm", "fits_most_watches": True,
                          "colour": "cognac", "leather": "cowhide", "buckle": "steel", "stitching": "cream", "inner_side": "tan"})


def settle(c, rid, until=lambda r: r["status"] != "running" and not r["busy"], seconds=180):
    end = time.time() + seconds
    while time.time() < end:
        r = c.get(f"/api/ws/{E}/runs/{rid}").json()
        if until(r):
            return r
        time.sleep(0.05)
    raise AssertionError(f"run {rid} did not settle: {r['status']}")


def waiting(r):
    return next(k for k, s in r["steps"].items() if s["status"] == "waiting")


def act(c, rid, item, action, code=200, **payload):
    r = c.post(f"/api/ws/{E}/runs/{rid}/items/{item}/{action}", json={"payload": payload}, headers=H)
    assert r.status_code == code, r.text
    return settle(c, rid)


def video_facts(path: Path):
    log = editor._run(["-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"])
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
    return media.probe(path)[0], bool(re.search(r"1080x1920", log)), lufs


# ---- the whole video, free ----
def test_dry_run_builds_the_example_video(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    rid = post(client, f"ws/{E}/bots/story_gift/run", {"inputs": {"cost_mode": "lean"}})["id"]
    r = settle(client, rid)
    assert waiting(r) == "ok_variant" and r["ctx"]["why"].startswith("Rotating evenly")
    decide(client, rid, cost_mode="nope", code=409)
    decide(client, rid, cost_mode="lean", **VARIANT)

    r = settle(client, rid)
    assert waiting(r) == "ok_idea", r["steps"]
    assert r["ctx"]["idea_errors"] == [] and r["ctx"]["idea"]["engraving"]["line1"] == "Festgeschnallt fürs Leben."
    fields = {f["key"]: f for f in r["steps"]["ok_idea"]["output"]["fields"]}
    assert "S6.motion" in fields and "S1.zoom" in fields  # lean: S1 is a still, S6 a clip
    decide(client, rid, **{"S3.vo": "Dann hab ich das gefunden – für nur 24,90 €!"}, code=409)  # price and "!" are refused
    decide(client, rid)

    r = settle(client, rid)
    assert waiting(r) == "ok_images"
    board = r["steps"]["ok_images"]["output"]["board"]
    assert [b["id"] for b in board] == ["S1", "S2", "S3", "S4", "S5", "S6", "S7"] and all(b["file"] for b in board)
    assert all(b["actions"] == ["approve", "regenerate"] for b in board)
    s5 = r["ctx"]["scenes"]["S5"]["final_prompt"]
    assert '"Festgeschnallt fürs Leben." / "Kein Umtausch."' in s5 and realism.PRODUCT_LOCK in s5
    assert realism.PRODUCT_LOCK not in r["ctx"]["scenes"]["S2"]["final_prompt"]  # S2 shows his OLD strap
    decide(client, rid, code=409)  # not every picture is approved yet
    old = r["ctx"]["scenes"]["S3"]["file"]
    r = act(client, rid, "S3", "regenerate", prompt="Hands open a small black box on a light oak table.")
    assert r["ctx"]["scenes"]["S3"]["file"] != old and r["ctx"]["scenes"]["S3"]["prompt"].startswith("Hands open")
    act(client, rid, "S2", "regenerate", code=200, prompt='A sign that says "Hallo".')
    assert "quoted text" in settle(client, rid)["ctx"]["problems"]["S2"]
    for sid in ["S1", "S2", "S3", "S4", "S5", "S6", "S7"]:
        act(client, rid, sid, "approve", approved=True)
    decide(client, rid)

    r = settle(client, rid)
    assert waiting(r) == "ok_voice", r["steps"]
    out = r["steps"]["ok_voice"]["output"]
    assert out["file"].endswith(".mp4") and [b["kind"] for b in out["board"]] == ["voice"] * 7
    before = r["ctx"]["scenes"]["S6"]["audio"]
    act(client, rid, "S6", "line", text="Er hat laut gelacht!", code=200)
    assert "exclamation" in settle(client, rid)["ctx"]["problems"]["S6"]
    r = act(client, rid, "S6", "line", text="Er hat Tränen gelacht, ehrlich.")
    assert r["ctx"]["scenes"]["S6"]["audio"] != before and r["ctx"]["scenes"]["S6"]["vo_text"] == "Er hat Tränen gelacht, ehrlich."
    decide(client, rid)

    r = settle(client, rid)
    assert waiting(r) == "ok_clips" and [b["id"] for b in r["steps"]["ok_clips"]["output"]["board"]] == ["S6"]
    decide(client, rid, code=409)
    act(client, rid, "S6", "clip_set", clip_in=0.8)
    r = act(client, rid, "S6", "approve", what="clip", approved=True)
    assert r["ctx"]["scenes"]["S6"]["clip_in"] == 0.8 and r["ctx"]["scenes"]["S6"]["clip_ok"]
    decide(client, rid)

    r = settle(client, rid)
    assert waiting(r) == "ok_video", r["steps"]
    seconds, size_ok, lufs = video_facts(store().files / r["ctx"]["video"])
    assert size_ok and 22 <= seconds <= 30.5 and abs(lufs + 14) < 1.5
    decide(client, rid, caption="Was würdest du gravieren? #gravur #geschenk #fürihn")
    r = settle(client, rid)
    assert r["status"] == "done"
    item = store().outbox()[0]
    assert item["file"] == r["ctx"]["video"] and item["body"].startswith("Was würdest du")

    # nothing was paid, and the experiment is recorded with every variant dimension
    assert store().video_spent() == 0
    video = store().videos("story_gift")[0]
    assert {k: video[k] for k in VARIANT} == VARIANT and video["engraving"] == "Festgeschnallt fürs Leben. / Kein Umtausch."
    post(client, f"ws/{E}/experiments/{rid}/stats", dict(views=1000, avg_watch_pct=41, likes=80, comments=6, shares=4, saves=9))
    ex = client.get(f"/api/ws/{E}/experiments").json()
    row = ex["styles_data"]["story_gift"]["videos"][0]
    assert row["score"] == experiments.score(row) and row["posted_at"]
    assert ex["styles_data"]["story_gift"]["every_days"] == 6 and ex["budget"] == config.VIDEO_MONTHLY_BUDGET_USD


def test_stills_only_skips_clips_and_cold_open_reuses_the_reaction(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    rid = post(client, f"ws/{E}/bots/story_gift/run", {"inputs": {"cost_mode": "stills_only"}})["id"]
    settle(client, rid)
    decide(client, rid, cost_mode="stills_only", **{**VARIANT, "hook_type": "cold_open"})
    r = settle(client, rid)
    decide(client, rid, **{"S1.vo": "So kam's dazu:"})
    r = settle(client, rid)
    board = r["steps"]["ok_images"]["output"]["board"]
    assert board[0]["actions"] == [] and board[0]["file"] == board[5]["file"]  # S1 shows the S6 picture
    for sid in ["S2", "S3", "S4", "S5", "S6", "S7"]:
        act(client, rid, sid, "approve", approved=True)
    decide(client, rid)
    decide(client, settle(client, rid)["id"])
    r = settle(client, rid)
    assert r["steps"]["ok_clips"]["status"] == "skipped" and waiting(r) == "ok_video"


def test_live_path_with_google_mocked(client, monkeypatch, tmp_path):
    """Request shapes, the re-ask, the S5 auto-regeneration, the ledger, and: no clip before every picture is approved."""
    import base64
    import io

    import httpx
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 112), "brown").save(buf, "JPEG")
    jpg = buf.getvalue()
    clip = tmp_path / "c.mp4"
    media._ffmpeg("-f", "lavfi", "-i", "testsrc=s=720x1280:d=8", "-f", "lavfi", "-i", "sine=d=8", "-shortest", str(clip))
    calls, reads, real = [], [], httpx.AsyncClient
    good = {**EXAMPLE, **VARIANT, "cast_id": "cast_live"}

    def google(request):
        body = json.loads(request.content)
        url = str(request.url)
        calls.append((url, body))
        if config.TTS_MODEL in url:
            assert body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == config.TTS_VOICE
            assert "systemInstruction" not in body
            assert "not an announcer" not in body["contents"][0]["parts"][0]["text"]
            pcm = base64.b64encode(b"\0\0" * 24000 * 2).decode()
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": pcm}}]}}]})
        if url.endswith(":generateContent"):
            parts = body["contents"][0]["parts"]
            if any("inlineData" in p for p in parts):  # a picture check
                text = parts[-1]["text"]
                if text.startswith("Read the text"):
                    reads.append(1)
                    answer = {"text": "Festgeschnalt fürs Lebn / Kein Umtausch" if len(reads) == 1 else
                              "Festgeschnallt fürs Leben. / Kein Umtausch."}
                elif text.startswith("Is there any readable"):
                    answer = {"text_or_logo": False, "what": ""}
                else:
                    answer = {"match": True, "physics_ok": True, "obvious_failure": False, "problems": ""}
            else:  # the idea: first too long a hook, then right
                first = sum(1 for u, b in calls if u.endswith(":generateContent") and "systemInstruction" in b
                            and "Stilvan" in b["systemInstruction"]["parts"][0]["text"]) == 1
                answer = {**good, "hook_text": "Das ist ein viel zu langer Hook mit zu vielen Worten"} if first else good
                if not first:
                    assert "problems_to_fix" in parts[0]["text"] and "hook text" in parts[0]["text"]
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
                                             "usageMetadata": {"promptTokenCount": 2000, "candidatesTokenCount": 300}})
        kind = body["response_format"]["type"]
        data = base64.b64encode(jpg if kind == "image" else clip.read_bytes()).decode()
        return httpx.Response(200, json={"usage": {}, "steps": [{"type": "model_output", "content": [{"type": kind, "data": data}]}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(google)))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(config, "VIDEO_MONTHLY_BUDGET_USD", 20.0)
    post(client, f"ws/{E}/casts", dict(id="cast_live", label="Live", kind="couple",
                                       giver="a woman in her 30s with red hair and a green coat",
                                       receiver="a man in his 30s with black hair and a white shirt"))
    for key in ("giver", "receiver"):
        for shot in ("front", "half"):
            post(client, f"ws/{E}/casts/cast_live/{key}/{shot}/generate", {})
            post(client, f"ws/{E}/casts/cast_live/{key}/{shot}/approve", {"done": True})
    post(client, f"ws/{E}/casts/cast_live/approve", {"done": True})
    half = next(b for u, b in calls if "interactions" in u and "half-body" in b["input"][0]["text"])
    assert len(half["input"]) == 2  # the half-body shot uses the front portrait

    rid = post(client, f"ws/{E}/bots/story_gift/run", {"inputs": {"cost_mode": "lean"}})["id"]
    assert "2 real photos" in settle(client, rid)["steps"]["brief"]["output"]["Stopped"]  # no strap photos: no paid video
    for kind in ("outer", "inner", "buckle"):
        assert client.post(f"/api/ws/{E}/catalog/products/stilvan_cognac_20/photos?kind={kind}", content=jpg, headers=H).status_code == 200
    post(client, f"ws/{E}/runs/{rid}/retry", {})
    r = settle(client, rid)
    assert waiting(r) == "ok_variant" and r["ctx"]["variant"]["cast_id"] == "cast_live"
    before = len(calls)
    decide(client, rid, cost_mode="lean", **{**VARIANT, "cast_id": "cast_live"})
    r = settle(client, rid)
    assert waiting(r) == "ok_idea" and r["ctx"]["idea_errors"] == [] and len(calls) - before == 2  # asked, then re-asked once
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_images", r["steps"]
    s5 = r["ctx"]["scenes"]["S5"]
    assert s5["attempts"] == 2 and ["ok", "Engraving reads correctly"] in s5["badges"] and not s5["flag"]
    assert not any(b.get("response_format", {}).get("type") == "video" for _, b in calls)  # no clip yet
    s7 = next(b for u, b in calls if "interactions" in u and "grins at her" in b["input"][0]["text"])
    # 3 strap photos + 2 half-body + 2 front = 7 > 6, so: the best two strap photos and both half-body shots
    assert len(s7["input"]) == 1 + 4 and realism.PRODUCT_LOCK in s7["input"][0]["text"]
    strap_check = next(b for u, b in calls if u.endswith(":generateContent") and "reference photos of the real product"
                       in b["contents"][0]["parts"][-1]["text"])
    assert len(strap_check["contents"][0]["parts"]) == 1 + 3 + 1  # the picture, 3 strap photos, the question
    for sid in ["S1", "S2", "S3", "S4", "S5", "S6", "S7"]:
        act(client, rid, sid, "approve", approved=True)
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_voice" and all(sc["vo_seconds"] == 2.0 for sc in r["ctx"]["scenes"].values())
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_clips"
    videos = [b for _, b in calls if b.get("response_format", {}).get("type") == "video"]
    assert len(videos) == 1 and videos[0]["input"][1]["text"].startswith("<FIRST_FRAME> He bursts out laughing")
    assert "No speech" in videos[0]["input"][1]["text"]
    act(client, rid, "S6", "approve", what="clip", approved=True)
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_video" and video_facts(store().files / r["ctx"]["video"])[1]
    kinds = {row["kind"] for row in store().ledger()["by_kind"]}
    assert {"idea", "image", "vision", "tts", "clip"} <= kinds
    assert abs(store().run_cost(rid) - sum(x["cost"] for x in store().ledger()["rows"] if x["run_id"] == rid)) < 1e-9


# ---- rules ----
def test_example_idea_passes_and_bad_text_is_caught():
    errors, warnings, _ = compliance.check(EXAMPLE, STYLE.spec, PRODUCT, VARIANT, [])
    assert errors == [] and STYLE.validate(EXAMPLE) == []
    assert sum(len(compliance.words(s["vo"])) for s in EXAMPLE["scenes"]) == 59
    bad = json.loads(json.dumps(EXAMPLE))
    bad["scenes"][3]["vo"] = "Das beste Armband, nur 19 € und unsere Kunden lieben es!"
    bad["scenes"][1]["image_prompt"] += ' A poster reads "SALE".'
    bad["caption"] = "Perfekt für die Apple Watch #rolex"
    errors, _, _ = compliance.check(bad, STYLE.spec, PRODUCT, VARIANT, [EXAMPLE])
    text = " ".join(errors)
    for expected in ("no prices", "exclamation", "superlatives", "customers", "quoted text", "Apple only", "brand names",
                     "engraving was used", "hook was used"):
        assert expected in text, expected
    apple = {**PRODUCT, "apple_watch": True, "fits_most_watches": False}
    errors, _, _ = compliance.check(EXAMPLE, STYLE.spec, apple, VARIANT, [])
    assert any("fast jede Uhr" in e for e in errors)
    broken = {**EXAMPLE, "scenes": EXAMPLE["scenes"][:6], "engraving": {"line1": "x" * 29, "line2": ""}}
    assert any("scenes" in e for e in STYLE.validate(broken)) and any("line1" in e for e in STYLE.validate(broken))


def test_realism_and_references(tmp_path):
    base = tmp_path / "catalog"
    (base / PRODUCT["id"]).mkdir(parents=True)
    product = {**PRODUCT, "photos": [{"file": f"p{i}.jpg", "kind": "outer", "rank": i} for i in range(4)]}
    for i in range(4):
        (base / PRODUCT["id"] / f"p{i}.jpg").write_bytes(b"x")
    cast = {**catalog.DEMO_CASTS[0], "people": [{**p, "front": f"{p['key']}-f.jpg", "half": f"{p['key']}-h.jpg"}
                                                for p in catalog.DEMO_CASTS[0]["people"]]}
    for p in cast["people"]:
        (tmp_path / p["front"]).write_bytes(b"x")
        (tmp_path / p["half"]).write_bytes(b"x")
    s7 = STYLE.scene("S7")
    full = realism.references(s7, cast, product, base, 14)
    assert [p.name for p in full] == ["p0.jpg", "p1.jpg", "p2.jpg", "p3.jpg", "giver-h.jpg", "receiver-h.jpg", "giver-f.jpg", "receiver-f.jpg"]
    assert [p.name for p in realism.references(s7, cast, product, base, 6)] == ["p0.jpg", "p1.jpg", "giver-h.jpg", "receiver-h.jpg"]
    prompt = realism.image_prompt(EXAMPLE["scenes"][6], s7, EXAMPLE, cast, product)
    assert realism.PRODUCT_LOCK in prompt and "five fingers" in prompt and "mustard-yellow" in prompt and realism.NO_TEXT in prompt
    motion = realism.motion_prompt(EXAMPLE["scenes"][5])
    assert motion.startswith("He bursts out laughing") and "The engraving is never shown in a clip." in motion


def test_captions_split_by_length_and_stay_in_the_safe_zone():
    timed = editor.word_times("Er hat Tränen gelacht.", 1.0, 2.0)
    assert timed[0][0] == 1.0 and abs(timed[-1][1] - 3.0) < 1e-9 and timed[2][1] - timed[2][0] > timed[0][1] - timed[0][0]
    assert [len(g) for g in editor.chunks(editor.word_times("a b c d e f. g", 0, 3), 4)] == [4, 2, 1]
    ass = editor.subtitles([(0.2, 2.0, "Er hat Tränen gelacht.")], "Hook", {**STYLE.spec["captions"], "label": "Szene nachgestellt"},
                           (1080, 1920), 10)
    assert ",5,64,162,0,1" in ass and "Szene nachgestellt" in ass and "&H004DC9FF" in ass  # margins keep the right 15% free


# ---- the experiment picker ----
def test_picker_rotates_then_uses_scores_and_respects_compat():
    casts = catalog.DEMO_CASTS
    products = [PRODUCT, {**PRODUCT, "id": "other"}]
    spec, rng = STYLE.spec, random.Random(4)
    history = []
    for _ in range(30):
        v, why = experiments.pick(spec, history, casts, products, rng)
        assert why.startswith("Rotating")
        kind = spec["compat"]["angle_cast"][v["angle"]]
        assert next(c for c in casts if c["id"] == v["cast_id"])["kind"] == kind
        assert v["engraving_tone"] in spec["compat"]["angle_tones"][v["angle"]]
        assert v["occasion"] != "vatertag" or v["angle"].startswith("dad_")
        history.append(v)
    angles = [v["angle"] for v in history[:7]]
    assert len(set(angles)) == 7  # even rotation: every angle once before any repeats
    scored = [{**v, "views": 1000, "avg_watch_pct": 80 if v["angle"] == "dad_funny" else 20, "likes": 10, "comments": 0,
               "shares": 0, "saves": 0} for v in history]
    picks = [experiments.pick(spec, scored, casts, products, random.Random(i)) for i in range(40)]
    best = [v for v, why in picks if why.startswith("Using")]
    assert best and all(v["angle"] == "dad_funny" for v in best) and any(why.startswith("Trying") for _, why in picks)
    assert experiments.score({"views": None}) is None


# ---- budget, retry with a cheaper mode, storage, secrets ----
def test_budget_guard_stops_before_paying_and_offers_cheaper(client, monkeypatch):
    from workspaces.engraving.styles.story_gift import recipe
    w = bots.ALL[E]
    t = flows.Tools(w, w.bot("story_gift"), 1)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    post(client, f"ws/{E}/video-settings", {"budget": 0.5, "cost_mode": "lean"})
    with pytest.raises(flows.Blocked, match="stills_only"):
        recipe.guard(t, {"cost_mode": "lean"}, "1 AI clip(s)", 0.556)
    recipe.guard(t, {"cost_mode": "lean"}, "the scene pictures", 0.3)
    store().add_usage(1, "story_gift", "m", 0, 0, 0.45, "image", "story_gift")
    with pytest.raises(flows.Blocked, match="video budget"):
        t.can_spend(0.1)
    assert flows.Tools(w, w.bot("ads"), 1)._budget(0.1) is None  # bots without a style are not affected
    rid = store().create_run("story_gift", "x", {"cost_mode": "lean"}, {"clips": {"status": "blocked"}}, None, 99)
    store().update_run(rid, "blocked", {"cost_mode": "lean"}, {"clips": {"status": "blocked"}})
    post(client, f"ws/{E}/runs/{rid}/retry", {"set": {"cost_mode": "cheap"}}, 409)
    post(client, f"ws/{E}/runs/{rid}/retry", {"set": {"cost_mode": "stills_only"}})
    assert store().run(rid)["ctx"]["cost_mode"] == "stills_only"


def test_migration_keeps_old_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    con = sqlite3.connect(tmp_path / "old.db")
    con.executescript(db.SCHEMA)
    con.execute("INSERT INTO lessons (area,text) VALUES ('video','No trains')")
    con.execute("INSERT INTO usage (run_id,bot,model,tokens_in,tokens_out,cost) VALUES (1,'videos','m',0,0,0.5)")
    con.commit()
    con.close()
    s = db.Store("old")
    assert s.lessons()[0]["style"] == "single_take" and s.lessons()[0]["role"] == ""
    assert s.video_spent() == 0.5  # the old single_take cost counts toward the shared video budget
    s.add_lesson("picture", "Engraving centred", "you", "story_gift", "engraving")
    assert [x["text"] for x in s.lessons("story_gift")] == ["Engraving centred"]
    db.Store("old")  # opening again applies nothing twice
    assert sqlite3.connect(tmp_path / "old.db").execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_lessons_apply_to_their_style_and_scene(client):
    s = store()
    s.add_lesson("picture", "General story rule", "you", "story_gift", "")
    s.add_lesson("picture", "Engraving centred", "you", "story_gift", "engraving")
    s.add_lesson("picture", "Show his face", "you", "single_take", "")
    w = bots.ALL[E]
    story = flows.Tools(w, w.bot("story_gift"), 1)
    assert story.lessons(role="engraving")["picture"] == ["General story rule", "Engraving centred"]
    assert story.lessons(role="hook")["picture"] == ["General story rule"]
    assert story.lessons()["picture"] == ["General story rule", "[engraving] Engraving centred"]
    assert flows.Tools(w, w.bot("videos"), 1).lessons()["picture"] == ["Show his face"]


def test_registry_and_secrets(client, monkeypatch):
    assert {n: s.active for n, s in STYLES.items()} == {"brand_ad": True, "pov_text_only": False, "single_take": True, "story_gift": True,
                                                       "strap_swap_asmr": False, "ugc_story": True, "unboxing": False}
    assert [b["id"] for b in bots.ALL[E].bots()][:4] == ["manager", "brand_ad", "videos", "story_gift"]
    monkeypatch.setenv("SOME_KEY", "from-env")
    monkeypatch.setenv("SECRET_MANAGER_PROJECT", "")
    assert vault.secret("SOME_KEY") == "from-env" and vault.secret("MISSING_KEY") == ""


def test_catalog_and_cast_api(client):
    c = client
    cat = c.get(f"/api/ws/{E}/catalog").json()
    assert [p["id"] for p in cat["products"]][:1] == ["stilvan_cognac_20"] and cat["products"][0]["example"]
    body = dict(id="cast_couple_test", label="Test", kind="couple", giver="a woman in her 30s with red hair and a green coat",
                receiver="a man in his 30s with black hair and a white shirt")
    post(c, f"ws/{E}/casts", body)
    for key in ("giver", "receiver"):
        for shot in ("front", "half"):
            post(c, f"ws/{E}/casts/cast_couple_test/{key}/{shot}/generate", {})
    post(c, f"ws/{E}/casts/cast_couple_test/approve", {"done": True}, 409)  # pictures not approved yet
    for key in ("giver", "receiver"):
        for shot in ("front", "half"):
            post(c, f"ws/{E}/casts/cast_couple_test/{key}/{shot}/approve", {"done": True})
    post(c, f"ws/{E}/casts/cast_couple_test/approve", {"done": True})
    cast = store().cast("cast_couple_test")
    assert cast["status"] == "approved" and c.get(f"/api/ws/{E}/files/{cast['people'][0]['half']}").status_code == 200
    post(c, f"ws/{E}/catalog/products", dict(id="real_one", name="Echt", fit="22 mm", colour="black", leather="cowhide",
                                             buckle="steel pin", stitching="white", inner_side="tan", apple_watch=True,
                                             fits_most_watches=True), 422)
