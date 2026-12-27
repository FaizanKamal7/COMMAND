"""The timeline file: same look as before, checks, versions, texts and sound, and no AI call while rendering."""
import copy
import re

import httpx
import pytest
from PIL import Image

from app import config, editor, media, render, timeline, tts
from tests.test_app import E, client, store  # noqa: F401
from tests.test_video import jpg, make  # noqa: F401

CAPTIONS = dict(font="Montserrat-ExtraBold.ttf", size=82, colour="#FFFFFF", highlight="#FFC94D", outline=6, max_words_on_screen=4,
                safe_right=.15, hook_size=92, hook_seconds=1.0, label="Szene nachgestellt")
CARD = dict(seconds=1.0, shop="Stilvan", line="Dein Text. Dein Armband.", question="Was würde auf deinem stehen?", small="Nur das Armband",
            dissolve_frames=3)


@pytest.fixture
def base(tmp_path):
    Image.new("RGB", (768, 1376), "#804020").save(tmp_path / "a.jpg")
    media._ffmpeg("-f", "lavfi", "-i", "testsrc2=s=360x640:r=24:d=3", "-f", "lavfi", "-i", "sine=d=3", "-shortest", str(tmp_path / "c.mp4"))
    tts.stub("Er hat Tränen gelacht.", tmp_path / "v.wav")
    return tmp_path


def compose(base):
    return editor.compose([editor.Segment("still", base / "a.jpg", 2.0, "pan_left"), editor.Segment("clip", base / "c.mp4", 1.5, clip_in=.5)],
                          [editor.Voice(.15, base / "v.wav", "Er hat Tränen gelacht.")], base, hook="Hook", captions=CAPTIONS, card=CARD,
                          audio={"lufs": -14, "ambient_db": -20})


def test_every_text_shot_and_sound_is_its_own_item(base):
    tl = compose(base)
    assert timeline.problems(tl) == [] and tl["canvas"]["frames"] == 60 + 45 + 30 - 3
    items = {i["id"]: i for i in tl["items"]}
    assert [i["id"] for i in timeline.shots_of(tl)] == ["shot-1", "shot-2", "end"]
    caps = [i for i in tl["items"] if i["track"] == "captions"]
    assert len(caps) == 4 and [s.get("color") for s in caps[1]["spans"]] == [None, "#FFC94D", None, None]
    assert all(a["start"] + a["frames"] == b["start"] for a, b in zip(caps, caps[1:]))
    assert {"end-shop", "end-line", "end-question", "end-small", "hook", "label", "voice-1", "room-2"} <= set(items)
    assert items["voice-1"]["start"] == 4.5 and items["shot-1"]["file"] == "a.jpg"
    assert tl["transitions"] == [{"from": "shot-2", "to": "end", "type": "dissolve", "frames": 3}]


def test_texts_start_on_the_frame_the_subtitle_renderer_uses():
    for frame in range(0, 2000):
        assert timeline.first_frame(timeline.centiseconds(frame) / 100) == frame


def test_bad_timelines_are_refused(base):
    good = compose(base)
    for change, reason in ((lambda t: t["items"][0].update(file="../../.env"), "inside"),
                           (lambda t: t["items"][0].update(file="C:/x.jpg"), "inside"),
                           (lambda t: t["items"][0].update(frames=70), "overlap"), (lambda t: t["items"][0].update(start=1.5), "frame numbers"),
                           (lambda t: t["transitions"][0].update(frames=9), "does not fit"), (lambda t: t["items"][0].pop("kind"), "damaged"),
                           (lambda t: t["items"][1].update(id="shot-1"), "same id")):
        bad = copy.deepcopy(good)
        change(bad)
        assert reason in " ".join(timeline.problems(bad)), reason
        with pytest.raises(ValueError):
            timeline.save(base / "videos" / "1", bad, {})


def test_versions_are_never_overwritten(base):
    folder, tl = base / "videos" / "1", compose(base)
    assert [timeline.save(folder, tl, {"source": s}) for s in ("app", "editor")] == [1, 2]
    assert timeline.load(folder)["version"] == {"source": "editor", "number": 2} and timeline.load(folder, 1)["version"]["source"] == "app"
    with pytest.raises(LookupError):
        timeline.load(folder, 3)


def test_transitions_animations_and_music_render(base):
    tl = compose(base)
    shots = timeline.shots_of(tl)
    shots[1]["start"] -= 10  # the second shot slides in over the first one
    shots[2]["start"] -= 10
    tl["canvas"]["frames"] -= 10
    tl["transitions"].append({"from": "shot-1", "to": "shot-2", "type": "slide", "frames": 10, "direction": "up"})
    for i in tl["items"]:
        if i["attached"] if i["kind"] == "text" else False:
            i["start"] -= 10
    look = timeline.style("Lora SemiBold", 60, shadow={"x": 0, "y": 3, "blur": 6, "color": "#000000", "opacity": .6})
    for n, preset in enumerate(("pop", "fade", "slide", "typewriter")):
        tl["items"].append(timeline.text(f"t{n}", "hook", 5, 50, "Größe {x}", look, 500, 1200 + 90 * n, animation={"preset": preset}))
    tl["items"] += timeline.stacked_hook([{"text": "Du", "weight": "small", "start": 0}, {"text": "Geschenk", "weight": "big", "start": 8}], 40)
    voice = {**next(i for i in tl["items"] if i["id"] == "voice-1"), "frames": 45}
    total = tl["canvas"]["frames"]
    keys = timeline.duck([voice], 0, total)
    assert min(k["db"] for k in keys) == -12 and [k["frame"] for k in keys] == sorted({k["frame"] for k in keys})
    tl["items"].append(timeline.sound("music", "music", 0, "v.wav", loop=True, frames=total, volume=-6, keyframes=keys))
    tl["tracks"] = timeline.new(1080, 1920, total, tl["items"], [], {})["tracks"]
    assert timeline.problems(tl) == []
    for music in (True, False):
        render.render(tl, base, base / f"{music}.mp4", preview=True, music=music)
        assert abs(media.probe(base / f"{music}.mp4")[0] - total / 30) < .1
    sound = [editor._run(["-i", str(base / f"{m}.mp4"), "-map", "0:a", "-f", "md5", str(base / f"{m}.md5")]) and
             (base / f"{m}.md5").read_text() for m in (True, False)]
    assert sound[0] != sound[1]


def test_old_one_clip_video_also_has_a_timeline_that_looks_the_same(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    from tests.test_app import decide, wait
    r = make(client, "Moving photo")
    while r["status"] == "waiting" and "ok_video" not in [k for k, s in r["steps"].items() if s["status"] == "waiting"]:
        decide(client, r["id"])
        r = wait(client, r["id"])
    files = store().files
    tl = timeline.load(files / "videos" / str(r["id"]))
    assert timeline.problems(tl) == [] and tl["version"]["video"] == r["ctx"]["video"] and tl["canvas"]["width"] == 720
    monkeypatch.setattr(httpx, "AsyncClient", None)  # rendering calls nobody
    render.render(tl, files, files / "again.mp4")
    log = editor._run(["-i", str(files / r["ctx"]["video"]), "-i", str(files / "again.mp4"), "-lavfi", "ssim", "-f", "null", "-"])
    assert float(re.findall(r"All:([\d.]+)", log)[-1]) > .97, log[-300:]
    assert abs(media.probe(files / "again.mp4")[0] - media.probe(files / r["ctx"]["video"])[0]) < .1
