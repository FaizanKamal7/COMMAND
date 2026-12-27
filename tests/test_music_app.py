"""The Music page and music in a whole story video. Dry run or fake services only."""
import base64

import httpx
import pytest

from app import config, editor, media, music, render, timeline
from app import music_providers as mp
from tests.test_app import E, H, client, decide, post, store  # noqa: F401
from tests.test_music import rms, serve, sse, sound
from tests.test_story_gift import VARIANT, act, settle, waiting


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    async def none():
        return False
    monkeypatch.setattr(mp, "local_ready", none)
    build = editor.build  # the small preview size: these tests check the sound, test_story_gift checks the full picture
    monkeypatch.setattr(editor, "build", lambda *a, **kw: build(*a, **{**kw, "preview": True}))


def page(c):
    return c.get(f"/api/ws/{E}/music").json()


def upload(c, code=200, model=music.ACE_STEP, mood="funny", data=None):
    r = c.post(f"/api/ws/{E}/music/upload", params=dict(mood=mood, bpm=100, model=model, note="mine"), content=data or mp.placeholder(100), headers=H)
    assert r.status_code == code, r.text
    return r.json()


def test_music_page(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    p = page(client)
    assert p["default"] == "openrouter-lyria-free" and not p["allow_paid"] and [x["id"] for x in p["providers"]] == ["openrouter-lyria-free"]
    t = post(client, f"ws/{E}/music/generate", {"provider": mp.DEFAULT, "mood": "warm", "bpm": 90})
    assert t["provider"] == music.DRY and not t["kept"] and t["cost"] == 0
    assert client.get(f"/api/ws/{E}/files/{t['file']}").status_code == 200
    assert client.get(f"/api/ws/{E}/files/music/{t['id']}/music.yaml").status_code == 404
    post(client, f"ws/{E}/music/{t['id']}/keep", {"kept": True})
    upload(client, 422, model="other")
    upload(client, 422, data=b"#EXTM3U\nhttp://x")
    assert upload(client)["kept"]
    assert len(page(client)["tracks"]) == 2
    post(client, f"ws/{E}/music/{t['id']}/remove", {})
    post(client, f"ws/{E}/music/{t['id']}/remove", {}, 404)
    assert len(page(client)["tracks"]) == 1


def test_paid_music_is_off_then_booked_and_guarded(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    data = base64.b64encode(mp.placeholder(90)).decode()
    seen = serve(monkeypatch, lambda r: sse(sound(data), {"usage": {"cost": 0.04}}))
    paid = {"provider": "openrouter-lyria", "mood": "warm", "bpm": 90}
    post(client, f"ws/{E}/music/generate", paid, 409)
    assert not seen
    post(client, f"ws/{E}/music/settings", {"allow_paid": True})
    assert "openrouter-lyria" in [x["id"] for x in page(client)["providers"]]
    before = store().video_spent()
    assert post(client, f"ws/{E}/music/generate", paid)["cost"] == 0.04
    assert store().video_spent() == pytest.approx(before + 0.04)
    store().save_settings("_video", {"budget": 0.05, "cost_mode": "lean"})
    post(client, f"ws/{E}/music/generate", paid, 409)
    assert len(seen) == 1
    serve(monkeypatch, lambda r: httpx.Response(404, json={"error": {"code": 404, "message": "This model is unavailable for free."}}))
    r = client.post(f"/api/ws/{E}/music/generate", json={"provider": mp.DEFAULT, "mood": "warm", "bpm": 90}, headers=H)
    assert r.status_code == 409 and "unavailable for free" in r.json()["detail"]


def story(c, monkeypatch):
    """A stills-only video up to its last approval."""
    monkeypatch.setattr(config, "DRY_RUN", True)
    rid = post(c, f"ws/{E}/bots/story_gift/run", {"inputs": {"cost_mode": "stills_only"}})["id"]
    settle(c, rid)
    decide(c, rid, cost_mode="stills_only", **VARIANT)
    r = settle(c, rid)
    mood = next(f for f in r["steps"]["ok_idea"]["output"]["fields"] if f["key"] == "music_mood")
    assert mood["value"] == "funny" and mood["options"] == list(music.MOODS)
    decide(c, rid)
    settle(c, rid)
    for sid in ["S1", "S2", "S3", "S4", "S5", "S6", "S7"]:
        act(c, rid, sid, "approve", approved=True)
    decide(c, rid)
    voice = settle(c, rid)
    decide(c, rid)
    r = settle(c, rid)
    assert waiting(r) == "ok_video", r["steps"]
    return rid, voice["steps"]["ok_voice"]["output"], r


def test_a_video_with_music_also_comes_without(client, monkeypatch, tmp_path):
    editor._run(["-f", "lavfi", "-i", "anoisesrc=c=pink:r=48000:a=0.3:seed=1", "-t", "24", str(tmp_path / "steady.wav")])
    t = upload(client, data=(tmp_path / "steady.wav").read_bytes())
    rid, voice, r = story(client, monkeypatch)
    assert not any("music" in w for w in voice["warnings"]) and r["ctx"]["music"] == t["id"]
    folder = store().files / "videos" / str(rid)
    tl = timeline.load(folder)
    [song] = [i for i in tl["items"] if i["track"] == "music"]
    assert song["file"] == t["file"] and song["frames"] == tl["canvas"]["frames"]
    full, quiet = store().files / r["ctx"]["video"], folder / "v0001-nomusic.mp4"
    assert quiet.is_file() and media.probe(full)[0] == pytest.approx(media.probe(quiet)[0], abs=.1)
    total, card = tl["canvas"]["frames"] / 30, next(i["start"] for i in tl["items"] if i["id"] == "end") / 30
    with_, without = rms(full, card + .5, total - card - 1.4), rms(quiet, card + .5, total - card - 1.4)
    print("end card, with and without music:", with_, without)
    assert with_ > -35 and without < with_ - 15
    # apart from the music it must be the video the app would render without music
    direct = tmp_path / "direct.mp4"
    render.render(tl, store().files, direct, preview=True, music=False)
    for start in (0, 5, 12):
        assert rms(quiet, start, 4) == pytest.approx(rms(direct, start, 4), abs=.3)
    decide(client, rid, caption="Was würdest du gravieren? #gravur #geschenk")
    assert settle(client, rid)["status"] == "done"
    item = client.get(f"/api/ws/{E}").json()["outbox"][0]
    assert item["with_music"] == 1
    got = client.get(f"/api/ws/{E}/videos/{rid}/file", params=dict(version=1, music=False, download=True))
    assert got.status_code == 200 and got.content == quiet.read_bytes()
    assert page(client)["tracks"][0]["uses"] == 1


def test_without_a_fitting_track_the_video_has_no_music(client, monkeypatch):
    upload(client, mood="romantic")
    rid, voice, r = story(client, monkeypatch)
    assert any("no kept track with the mood funny" in w for w in voice["warnings"]) and r["ctx"]["music"] == ""
    folder = store().files / "videos" / str(rid)
    assert not any(i["track"] == "music" for i in timeline.load(folder)["items"]) and not (folder / "v0001-nomusic.mp4").exists()
