"""The browser editor: timeline to FreeCut and back, saving, uploads, the final files, downloads. No browser and no AI here."""
import copy
import json
import zipfile

import httpx
import pytest

from app import bots, editor, finish, freecut, media, render, timeline, video_api
from tests.test_app import E, H, client  # noqa: F401
from tests.test_timeline import CAPTIONS, CARD, base, compose  # noqa: F401


@pytest.fixture
def quick(base, monkeypatch):  # noqa: F811
    """A small timeline with music, a loop, every animation, and a clip that is shorter than its shot."""
    tl = compose(base)
    media._ffmpeg("-f", "lavfi", "-i", "sine=220:d=1", str(base / "song.wav"))
    n, look = tl["canvas"]["frames"], timeline.style("Montserrat ExtraBold", 60, "#FFC94D", outline=4)
    tl["items"] += [timeline.text(f"a{i}", "hook", 40 + 15 * i, 52 + 15 * i, "Neu", look, 540, 1500, animation={"preset": a})
                    for i, a in enumerate(("pop", "typewriter", "slide", "fade"))]
    tl["items"].append(timeline.sound("song", "music", 0, "song.wav", loop=True, frames=n, volume=-18, fade_out=15,
                                      keyframes=[{"frame": 0, "db": 0}, {"frame": n - 20, "db": 0}, {"frame": n - 14, "db": 6}]))
    tl["tracks"] = timeline.new(1080, 1920, 1, tl["items"], [], {})["tracks"]
    assert timeline.problems(tl) == []
    return tl


def there(tl, base):  # noqa: F811
    project, files = freecut.write(tl, base, base / "videos" / "1", "engraving-1", "Test")
    return json.loads(json.dumps(project)), files


def item(project, ident):
    return next(i for i in project["timeline"]["items"] if i["id"] == ident)


def test_project_follows_freecuts_rules(quick, base):  # noqa: F811
    project, files = there(quick, base)
    line = project["timeline"]
    tracks = {t["id"]: t for t in line["tracks"]}
    assert "music" in tracks and line["tracks"][-1]["id"] == "music" and [t["order"] for t in line["tracks"]] == list(range(len(tracks)))
    assert tracks["label"]["order"] < tracks["captions"]["order"] < tracks["video"]["order"] < tracks["voice"]["order"]
    for t in tracks:  # nothing overlaps on a track, and everything has a file the server knows
        row = sorted((i["from"], i["from"] + i["durationInFrames"]) for i in line["items"] if i["trackId"] == t)
        assert all(a[1] <= b[0] for a, b in zip(row, row[1:])), t
    assert all(isinstance(i["from"], int) and i["durationInFrames"] >= 1 and i["trackId"] in tracks for i in line["items"])
    assert freecut.media_used(project) <= set(files) and all((base / f).is_file() for f in files.values())
    shots = sorted((i for i in line["items"] if i["trackId"] == "video"), key=lambda i: i["from"])
    assert shots[0]["from"] == 0 and shots[-1]["from"] + shots[-1]["durationInFrames"] == quick["canvas"]["frames"]
    assert all(a["from"] + a["durationInFrames"] == b["from"] for a, b in zip(shots, shots[1:]))
    join = line["transitions"][0]
    assert join["durationInFrames"] == 4 and join["rightClipId"] == "end" and item(project, "end")["from"] == 104
    assert [i["id"] for i in line["items"] if i["trackId"] == "music"] == ["song", "song~2", "song~3", "song~4", "song~5"]
    spans = item(project, "cap-1-1-2")["textSpans"]
    assert "".join(s["text"] for s in spans) == item(project, "cap-1-1-2")["text"] and spans[1]["color"] == "#FFC94D"
    assert freecut.music_tracks(project) == ["music"]


def test_unedited_project_gives_the_same_timeline(quick, base):  # noqa: F811
    project, files = there(quick, base)
    saved = copy.deepcopy(project)
    for i in saved["timeline"]["items"]:  # FreeCut adds fields and drops the .0
        i["originId"] = i["id"]
        i["transform"] = {k: int(v) if v == int(v) else v for k, v in i.get("transform", {}).items()}
    assert freecut.same(saved, project)
    tl, notes = freecut.read(saved, files, quick, project, base)
    assert notes == [] and tl["canvas"] == quick["canvas"] and tl["transitions"] == quick["transitions"] and tl["master"] == quick["master"]
    assert sorted(tl["items"], key=lambda i: i["id"]) == sorted(quick["items"], key=lambda i: i["id"])


def test_edits_come_back_and_the_rest_stays(quick, base):  # noqa: F811
    project, files = there(quick, base)
    edit = copy.deepcopy(project)
    line = edit["timeline"]
    item(edit, "hook")["text"] = "Neuer Hook"
    item(edit, "hook")["transform"]["y"] += 100
    item(edit, "voice-1").update({"from": 10, "volume": -3})
    item(edit, "shot-1")["effects"] = [{"id": "x", "enabled": True, "effect": {"type": "gpu-effect"}}]
    line["items"] = [i for i in line["items"] if i["id"] != "a0"]
    new = {**item(edit, "a1"), "id": "new", "text": "Extra", "from": 0, "durationInFrames": 20, "trackId": "track-9"}
    line["items"].append(new)
    line["tracks"].insert(0, {**line["tracks"][0], "id": "track-9", "name": "V9"})
    assert not freecut.same(edit, project)
    tl, notes = freecut.read(edit, files, quick, project, base)
    assert timeline.problems(tl) == []
    was, now = ({i["id"]: i for i in t["items"]} for t in (quick, tl))
    assert set(was) - set(now) == {"a0"} and set(now) - set(was) == {"new"}
    assert now["hook"]["text"] == "Neuer Hook" and abs(now["hook"]["y"] - was["hook"]["y"] - 100) < .2 and abs(now["hook"]["x"] - was["hook"]["x"]) < .2
    assert abs(now["hook"]["style"]["size"] - was["hook"]["style"]["size"]) < .01 and now["hook"]["anchor"] == "top"
    assert now["voice-1"]["start"] == 10 and now["voice-1"]["volume"] == -3 and now["new"]["track"] == "hook"
    assert any("shot-1" in n and "effect" in n for n in notes)
    assert all(now[i] == was[i] for i in now if i not in ("hook", "voice-1", "new", "shot-1", "shot-2", "end"))


def test_moved_shots_keep_their_zoom_and_transition(quick, base):  # noqa: F811
    project, files = there(quick, base)
    edit = copy.deepcopy(project)
    for i in edit["timeline"]["items"]:  # make the whole video start five frames later
        i["from"] += 5
    tl, _ = freecut.read(edit, files, quick, project, base)
    assert timeline.problems(tl) == [] and tl["canvas"]["frames"] == quick["canvas"]["frames"] + 5
    was, now = timeline.shots_of(quick), timeline.shots_of(tl)
    assert tl["transitions"] == [{**quick["transitions"][0]}]
    assert [(a["start"] + 5, a["frames"], a["file"], a["kind"], a["color"]) for a in was] == [(b["start"], b["frames"], b["file"], b["kind"], b["color"]) for b in now]
    for a, b in zip(was[0]["keyframes"], now[0]["keyframes"]):
        assert a["frame"] == b["frame"] and all(abs(a[k] - b[k]) < .01 for k in ("zoom", "x", "y"))
    assert abs(now[1]["in"] - was[1]["in"]) < 1.3  # whole frames of the clip


def test_one_corrected_caption_corrects_the_whole_group(quick, base):  # noqa: F811
    project, _ = there(quick, base)
    edit = copy.deepcopy(project)
    spans = item(edit, "cap-1-1-2")["textSpans"]
    spans[2]["text"] = spans[2]["text"].replace("Tränen", "Freudentränen")
    assert freecut.spread(edit, project)
    assert all("Freudentränen" in freecut._words(item(edit, f"cap-1-1-{n}")) for n in range(1, 5))
    assert item(edit, "cap-1-1-1")["textSpans"][0]["color"] == "#FFC94D" and not freecut.spread(copy.deepcopy(project), project)


def saved(client, tl, base):  # noqa: F811
    """The video as run 1 of the shop."""
    store = bots.ALL[E].store
    for f in base.glob("*.*"):
        if f.suffix in (".jpg", ".mp4", ".wav"):
            (store.files / f.name).write_bytes(f.read_bytes())
    media._ffmpeg("-f", "lavfi", "-i", f"color=s=1080x1920:r=30:d={tl['canvas']['frames'] / 30:.3f}", "-f", "lavfi", "-i", "sine", "-shortest",
                  "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(store.files / "run1-aaaa.mp4"))
    timeline.save(store.files / "videos" / "1", tl, {"source": "app", "video": "run1-aaaa.mp4"})
    return store.files / "videos" / "1"


def test_save_versions_drafts_and_conflicts(client, quick, base):  # noqa: F811
    folder = saved(client, quick, base)
    url = f"/api/editor/{E}-1"
    data = client.get(url).json()
    assert data["version"] == 1 and data["music"] == ["music"] and all("..\\" not in m["url"] for m in data["media"])
    assert client.get(data["media"][0]["url"]).status_code == 200
    send = lambda project, base_, draft=False: client.post(url + "/save", json={"project": project, "base": base_, "draft": draft}, headers=H)  # noqa: E731
    assert send(data["project"], 1).json() == {"version": 1, "reload": False}  # nothing changed, no new version
    edit = copy.deepcopy(data["project"])
    item(edit, "hook")["text"] = "Neu"
    assert send(edit, 1, True).json()["version"] == 1 and timeline.versions(folder) == [1]
    assert item(client.get(url).json()["project"], "hook")["text"] == "Neu"          # the draft is offered again
    assert item(client.get(url + "?saved=1").json()["project"], "hook")["text"] != "Neu"
    first = (folder / "v0001.json").read_bytes()
    assert send(edit, 1).json()["version"] == 2 and not (folder / "draft.json").exists()
    assert (folder / "v0001.json").read_bytes() == first
    assert send(edit, 1).status_code == 409                                          # another window was faster
    bad = copy.deepcopy(edit)
    item(bad, "shot-1")["mediaId"] = "../../keys.env"
    assert send(bad, 2).status_code == 409
    assert send({"timeline": 5}, 2).status_code == 409
    assert client.post(url + "/save", json={"project": edit, "base": 2}).status_code == 403  # other websites cannot save


def test_added_files_are_checked(client, quick, base):  # noqa: F811
    folder = saved(client, quick, base)
    url = f"/api/editor/{E}-1/media"
    put = lambda ident, name, data: client.post(url, params={"media_id": ident, "name": name}, content=data, headers=H).status_code  # noqa: E731
    assert put("abc", "neu.jpg", (base / "a.jpg").read_bytes()) == 200
    assert put("abc2", "x.html", b"<script>") == 409 and put("abc3", "x.jpg", b"no picture") == 409 and put("../x", "a.jpg", b"1") == 400
    assert client.get(url + "/abc").content == (base / "a.jpg").read_bytes()
    assert client.get(url + "/v0001.json").status_code == 404 and len(list(folder.glob("added-*"))) == 1


def test_final_files_are_checked_and_levelled(client, quick, base):  # noqa: F811
    folder = saved(client, quick, base)
    url, seconds = f"/api/editor/{E}-1", quick["canvas"]["frames"] / 30
    edit = client.get(url).json()["project"]
    item(edit, "hook")["text"] = "Neu"
    client.post(url + "/save", json={"project": edit, "base": 1}, headers=H)

    def upload(part, *args, ending):
        out = base / f"up{ending}"
        media._ffmpeg("-y", *args, str(out))
        assert client.post(url + "/export", params={"version": 2, "part": part}, content=out.read_bytes(), headers=H).status_code == 200
    video = lambda size, d: ("-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={d:.3f}", "-f", "lavfi", "-i", f"sine=300:d={d:.3f}", "-af", "volume=-15dB",  # noqa: E731
                             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac")
    done = lambda: client.post(url + "/finish", params={"version": 2}, json={}, headers=H)  # noqa: E731
    assert done().status_code == 409
    upload("nomusic", "-f", "lavfi", "-i", f"sine=500:d={seconds:.3f}", "-af", "volume=-25dB", ending=".wav")
    upload("full", *video("720x1280", seconds), ending=".mp4")
    assert "720x1280" in done().json()["detail"]
    upload("full", *video("1080x1920", seconds - 1), ending=".mp4")
    assert "seconds long" in done().json()["detail"] and not (folder / "v0002.mp4").exists()
    upload("full", *video("1080x1920", seconds), ending=".mp4")
    before = hash_of(folder / "v0002-full.export.mp4", base)
    result = done().json()
    for name in ("music", "nomusic"):
        assert abs(result[name]["lufs"] + 14) < .6 and result[name]["peak"] <= -1.4
    assert hash_of(folder / "v0002.mp4", base) == hash_of(folder / "v0002-nomusic.mp4", base) == before  # the picture was not encoded again
    assert finish.check(folder / "v0002.mp4", quick) == finish.check(folder / "v0002-nomusic.mp4", quick) == []
    page = f"/api/ws/{E}/videos/1"
    info = client.get(page).json()
    assert [(v["version"], v["ready"]) for v in info["versions"]] == [(2, True), (1, True)]
    r = client.get(page + "/file", params={"version": 2, "music": False, "download": True})
    assert r.content == (folder / "v0002-nomusic.mp4").read_bytes() and "without-music" in r.headers["content-disposition"]
    assert client.get("/api/ws/engraving/videos").json()[0]["run"] == 1


def hash_of(path, base):  # noqa: F811
    out = base / "hash.txt"
    media._ffmpeg("-y", "-i", str(path), "-map", "0:v", "-c", "copy", "-f", "md5", str(out))
    return out.read_text()


def test_app_version_without_music_and_kdenlive(client, quick, base, monkeypatch):  # noqa: F811
    folder = saved(client, quick, base)
    called = []
    monkeypatch.setattr(render, "render", lambda tl, files, out, *, preview=False, music=True: (called.append(music), out.write_bytes(b"x")))
    monkeypatch.setattr(httpx.AsyncClient, "send", lambda *a, **k: pytest.fail("no request to any server"))
    page = f"/api/ws/{E}/videos/1"
    for _ in range(2):
        assert client.get(page + "/file", params={"version": 1, "music": False}).content == b"x"
    assert called == [False]
    assert client.get(page + "/kdenlive", params={"version": 1}).status_code == 200
    with zipfile.ZipFile(folder / "v0001.kdenlive.zip") as z:
        names, otio = set(z.namelist()), json.loads(z.read("video.otio"))
        assert {"video.otio", "texts.ass", "README.txt", "media/a.jpg", "media/c.mp4", "sounds/voice-1.wav", "sounds/song.wav"} <= names
        assert "Neu" in z.read("texts.ass").decode()
    urls = [c["media_references"]["DEFAULT_MEDIA"]["target_url"] for t in otio["tracks"]["children"] for c in t["children"] if c["OTIO_SCHEMA"] == "Clip.2"]
    assert urls and set(urls) <= names
    shots = otio["tracks"]["children"][0]["children"]
    assert sum(c["source_range"]["duration"]["value"] for c in shots if c["OTIO_SCHEMA"] != "Transition.1") == quick["canvas"]["frames"]


def test_old_videos_can_be_opened_too(client, base):  # noqa: F811
    store = bots.ALL[E].store
    rid = store.create_run("video", "Alt", {}, {}, None, 5)
    name = f"run{rid}-aa.mp4"
    (store.files / name).write_bytes((base / "c.mp4").read_bytes())
    store.update_run(rid, "done", {"video": name}, {})
    page = f"/api/ws/{E}/videos/{rid}"
    assert client.get(page).json()["old"] == name
    got = client.post(page + "/import", json={}, headers=H).json()
    assert got["versions"][0]["ready"] and client.get(f"/api/editor/{E}-{rid}").json()["project"]["timeline"]["items"]


def test_editor_pages_are_locked_down(client, quick, base):  # noqa: F811
    saved(client, quick, base)
    r = client.get(f"/editor/{E}-1")
    assert r.status_code in (200, 409)  # 409: not built on this computer
    assert r.headers["cross-origin-embedder-policy"] == "require-corp" and "connect-src 'self'" in r.headers["content-security-policy"]
    if r.status_code == 200:
        assert 'id="loading"' in r.text and "/editor/_app/loading.js" in r.text and "Loading" in client.get("/editor/_app/loading.js").text
        script = "/editor/_app/" + next(p.relative_to(video_api.APP).as_posix() for p in (video_api.APP / "assets").glob("main-*.js"))
        small, plain = client.get(script), client.get(script, headers={"Accept-Encoding": "identity"})
        assert small.headers["content-encoding"] == "gzip" and "content-encoding" not in plain.headers and small.content == plain.content
        assert "immutable" in small.headers["cache-control"] and small.headers["content-type"].startswith("text/javascript")
    assert client.get(f"/editor/{E}-99").status_code == 404 and client.get("/editor/_app/..%2f..%2fmain.py").status_code == 404
    assert "content-security-policy" not in client.get("/").headers
