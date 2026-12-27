"""The backup way to edit: a zip for the free desktop program Kdenlive (25.04 or newer), with an OpenTimelineIO file, the media,
and the texts as a subtitle file. Every sound is written with its volume and fades already in it."""
import json
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from . import freecut, media, render, timeline
from .timeline import FPS

README = """How to open this video in Kdenlive

1. Install Kdenlive 25.04 or newer (free, https://kdenlive.org).
2. Unpack this zip into a folder. Keep the folder: Kdenlive reads the files from there.
3. File > OpenTimelineIO Import, choose video.otio. If it asks, use a project with {w}x{h} pixels and {fps} pictures per second.
4. Subtitles > Import Subtitle File, choose texts.ass. The font files are in the folder fonts; install them first.

Not included, because the exchange format has no place for it: the slow zoom of the pictures, and effects from the browser editor.
"""


def _time(frames: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(FPS), "value": float(round(frames))}


def _range(start: float, frames: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _time(start), "duration": _time(frames)}


def _thing(schema: str, name: str, **more) -> dict:
    return {"OTIO_SCHEMA": schema, "name": name, "metadata": {}, **more}


def _clip(name: str, file: str, start: float, frames: float, have: float) -> dict:
    ref = _thing("ExternalReference.1", Path(file).name, target_url=file, available_range=_range(0, have), available_image_bounds=None)
    return _thing("Clip.2", name, source_range=_range(start, frames), effects=[], markers=[], enabled=True,
                  media_references={"DEFAULT_MEDIA": ref}, active_media_reference_key="DEFAULT_MEDIA")


def _track(name: str, kind: str, rows: list[tuple[int, int, dict]], joins: dict[str, dict]) -> dict:
    """rows: (start, frames, clip). Gaps between them are filled."""
    children, at = [], 0
    for start, frames, clip in sorted(rows, key=lambda r: r[0]):
        if start > at:
            children.append(_thing("Gap.1", "", source_range=_range(0, start - at), effects=[], markers=[], enabled=True))
        if (t := joins.get(clip["name"])) and start == at:
            left = t["durationInFrames"] // 2
            children.append(_thing("Transition.1", "", transition_type="SMPTE_Dissolve", in_offset=_time(left), out_offset=_time(t["durationInFrames"] - left)))
        children.append(clip)
        at = start + frames
    return _thing("Track.1", name, kind=kind, children=children, source_range=None, effects=[], markers=[], enabled=True)


def export(tl: dict, project: dict, files: dict[str, str], base: Path, out: Path) -> None:
    line, canvas = project["timeline"], tl["canvas"]
    with TemporaryDirectory(prefix="kdenlive-") as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        packed, shots, sounds = set(), [], {}
        for i in (i for i in line["items"] if i["trackId"] == "video" and i.get("mediaId") in files):
            path = base / files[i["mediaId"]]
            name = f"media/{path.name}"
            if name not in packed:
                z.write(path, name)
                packed.add(name)
            f = freecut.facts(path)
            first = i.get("sourceStart", 0) * FPS / (i.get("sourceFps") or FPS) if i["type"] == "video" else 0
            have = f["seconds"] * FPS if i["type"] == "video" else FPS * 3600
            shots.append((i["from"], i["durationInFrames"], _clip(i["id"], name, first + (0 if i["type"] == "video" else FPS * 60), i["durationInFrames"], have)))
        for n, i in enumerate(i for i in tl["items"] if i["kind"] == "audio"):
            args, chain = render._sound({**i, "start": 0}, base, 0, canvas["frames"])
            wav = Path(tmp) / f"{i['id'].replace('~', '-')}.wav"
            media._ffmpeg(*args, "-filter_complex", chain, "-map", "[a0]", "-t", f"{canvas['frames'] / FPS:.3f}", "-c:a", "pcm_s16le", str(wav))
            z.write(wav, f"sounds/{wav.name}")
            long = max(1, int(freecut.facts(wav)["seconds"] * FPS))
            start = round(i["start"])
            lanes = sounds.setdefault(i["track"], [])
            lane = next((x for x in lanes if x[-1][0] + x[-1][1] <= start), None)
            if lane is None:
                lanes.append(lane := [])
            lane.append((start, long, _clip(i["text"][:40] or i["id"], f"sounds/{wav.name}", 0, long, long)))
        joins = {t["rightClipId"]: t for t in line.get("transitions") or []}
        names = {t[0]: t[2] for t in timeline.TRACKS}
        tracks = [_track("Shots", "Video", shots, joins),
                  *(_track(f"{names[t]} {n}" if n > 1 else names[t], "Audio", lane, {}) for t, lanes in sounds.items() for n, lane in enumerate(lanes, 1))]
        stack = _thing("Stack.1", "tracks", children=tracks, source_range=None, effects=[], markers=[], enabled=True)
        z.writestr("video.otio", json.dumps(_thing("Timeline.1", project["name"], global_start_time=None, tracks=stack), ensure_ascii=False, indent=1))
        texts = [i for i in tl["items"] if i["kind"] == "text"]
        z.writestr("texts.ass", render.ass(texts, (canvas["width"], canvas["height"]), 1))
        for path in {timeline.font_path(t["style"]["font"]) for t in texts}:
            z.write(path, f"fonts/{path.name}")
        z.writestr("README.txt", README.format(w=canvas["width"], h=canvas["height"], fps=FPS))
