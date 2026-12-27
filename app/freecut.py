"""Translates between the timeline (timeline.py) and a project of FreeCut, the video editor that runs in the browser.

FreeCut can do more than the timeline file can describe (effects, shapes, speed). So the FreeCut project is kept as it is next
to each edited version, and its own export is the final video. read() writes the same edit back into the timeline; whatever it
cannot describe is listed in the notes, never lost."""
import hashlib
import json
import mimetypes
import re
import struct
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageFont

from . import media, timeline
from .timeline import FPS

SCHEMA = 15  # FreeCut's project format at the commit that editor/build.py uses
EDGE = 60    # quietest volume FreeCut knows, in -dB
STILL = (".jpg", ".jpeg", ".png", ".webp")
SLIDES = {"left": "from-right", "right": "from-left", "up": "from-bottom", "down": "from-top"}


# ---- media ----
@lru_cache(maxsize=512)
def _facts(path: str, stamp: int, size: int) -> dict:
    file = Path(path)
    if file.suffix.lower() in STILL:
        with Image.open(file) as im:
            return {"kind": "image", "width": im.width, "height": im.height, "seconds": 0, "fps": FPS, "codec": im.format.lower(), "audio": ""}
    out = media.describe(file)
    seconds = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    picture = re.search(r"Video: (\w+).*?, (\d{2,5})x(\d{2,5})", out)
    rate, voice = re.search(r"([\d.]+) fps", out), re.search(r"Audio: (\w+)", out)
    if not seconds or not (picture or voice):
        raise ValueError(f"{file.name} is not a video, picture or sound the app can read.")
    long = int(seconds[1]) * 3600 + int(seconds[2]) * 60 + float(seconds[3])
    return {"kind": "video" if picture else "audio", "width": int(picture[2]) if picture else 0, "height": int(picture[3]) if picture else 0,
            "seconds": long, "fps": float(rate[1]) if picture and rate else FPS, "codec": picture[1] if picture else voice[1],
            "audio": voice[1] if voice else ""}


def facts(path: Path) -> dict:
    s = path.stat()
    return _facts(str(path), s.st_mtime_ns, s.st_size)


def media_id(name: str, path: Path) -> str:
    return "m" + hashlib.sha1(f"{name}|{path.stat().st_size}".encode()).hexdigest()[:20]


def metadata(ident: str, path: Path) -> dict:
    """What FreeCut wants to know about a file."""
    f, stat = facts(path), path.stat()
    out = {"id": ident, "storageType": "workspace", "fileName": path.name, "fileSize": stat.st_size,
           "mimeType": mimetypes.guess_type(path.name)[0] or "application/octet-stream", "duration": f["seconds"], "width": f["width"],
           "height": f["height"], "fps": f["fps"], "codec": f["codec"], "bitrate": round(stat.st_size * 8 / f["seconds"]) if f["seconds"] else 0,
           "tags": [], "createdAt": int(stat.st_mtime * 1000), "updatedAt": int(stat.st_mtime * 1000)}
    return {**out, **({"audioCodec": f["audio"], "audioCodecSupported": True} if f["audio"] else {})}


# ---- fonts and colours ----
@lru_cache
def _lift(font: str) -> float:
    """How much lower the subtitle renderer puts a line than a browser does, for a font of size 1."""
    data = timeline.font_path(font).read_bytes()
    at = {data[12 + 16 * i:16 + 16 * i]: struct.unpack(">I", data[20 + 16 * i:24 + 16 * i])[0]
          for i in range(struct.unpack(">H", data[4:6])[0])}
    em = struct.unpack(">H", data[at[b"head"] + 18:at[b"head"] + 20])[0]
    up, down = struct.unpack(">hh", data[at[b"hhea"] + 4:at[b"hhea"] + 8])
    win = struct.unpack(">H", data[at[b"OS/2"] + 74:at[b"OS/2"] + 76])[0]
    return win / em - ((timeline.line_ratio(font) - (up - down) / em) / 2 + up / em)


def _hex(color: str, opacity: float = 1) -> str:
    return color if opacity >= 1 else f"{color}{round(opacity * 255):02x}"


def _colour(value: str | None, default: str = "#FFFFFF") -> tuple[str, float]:
    """(#RRGGBB, opacity) of the ways FreeCut writes a colour."""
    value = (value or default).strip()
    if m := re.fullmatch(r"#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", value):
        return f"#{m[1]}", int(m[2], 16) / 255 if m[2] else 1.0
    if m := re.fullmatch(r"#([0-9A-Fa-f]{3})", value):
        return "#" + "".join(c * 2 for c in m[1]), 1.0
    if m := re.fullmatch(r"rgba?\(\s*(\d+)[ ,]+(\d+)[ ,]+(\d+)(?:[ ,/]+([\d.]+))?\s*\)", value):
        return "#" + "".join(f"{min(int(x), 255):02x}" for x in m.groups()[:3]), float(m[4] or 1)
    return default, 1.0


# ---- timeline > FreeCut ----
def _key(item: str, name: str, points: list[tuple[float, float]]) -> dict:
    keys: dict[int, float] = {}
    for f, v in points:
        keys[max(0, round(f))] = round(v, 4)
    return {"property": name, "keyframes": [{"id": f"{item}-{name}-{f}", "frame": f, "value": v, "easing": "linear"}
                                            for f, v in sorted(keys.items())]}


def _at(keys: list[dict], frame: float, field: str) -> float:
    if frame <= keys[0]["frame"]:
        return keys[0][field]
    for a, b in zip(keys, keys[1:]):
        if frame <= b["frame"]:
            return a[field] + (b[field] - a[field]) * (frame - a["frame"]) / max(b["frame"] - a["frame"], 1e-6)
    return keys[-1][field]


def _last_frame(path: Path, folder: Path) -> Path:
    """The last picture of a clip as a file: some shots stand still at the end longer than the clip is."""
    out = folder / f"still-{hashlib.sha1(f'{path.name}|{path.stat().st_size}'.encode()).hexdigest()[:12]}.png"
    if not out.exists():
        media._ffmpeg("-sseof", "-1", "-i", str(path), "-update", "1", str(out))
    return out


def _plain(color: str, size: tuple[int, int], folder: Path) -> Path:
    out = folder / f"color-{color[1:].lower()}.png"
    if not out.exists():
        Image.new("RGB", size, color).save(out)
    return out


class _Writer:
    def __init__(self, tl: dict, base: Path, folder: Path):
        self.tl, self.base, self.folder = tl, base, folder
        self.size = (tl["canvas"]["width"], tl["canvas"]["height"])
        self.items, self.keys, self.files, self.lanes = [], [], {}, {}

    def file(self, path: Path) -> tuple[str, dict]:
        name = path.resolve().relative_to(self.base.resolve()).as_posix()
        ident = media_id(name, path)
        self.files[ident] = name
        return ident, facts(path)

    def lane(self, track: str, start: int, frames: int) -> str:
        """FreeCut shows one item at a time on a track, so texts that are on screen together get a track each."""
        lanes = self.lanes.setdefault(track, [])
        for n, end in enumerate(lanes):
            if end <= start:
                lanes[n] = start + frames
                break
        else:
            n = len(lanes)
            lanes.append(start + frames)
        return track if n == 0 else f"{track}~{n + 1}"

    def add(self, item: dict, keys: list[dict] | None = None) -> None:
        self.items.append(item)
        if keys:
            self.keys.append({"itemId": item["id"], "properties": keys})

    def cover(self, f: dict) -> tuple[float, float]:
        r = max(self.size[0] / f["width"], self.size[1] / f["height"])
        return f["width"] * r, f["height"] * r

    def shot(self, i: dict, start: int, end: int, tail: int) -> None:
        """tail: frames after the end that a transition needs."""
        skip, n = start - i["start"], end - start
        base = {"id": i["id"], "trackId": "video", "from": start, "label": i["id"]}
        if i["kind"] == "clip":
            ident, f = self.file(self.base / i["file"])
            rate, first = f["fps"] / FPS, i["in"] + skip
            have = max(0, int((f["seconds"] - .5 / f["fps"]) * FPS - first))
            whole = min(n, have) if have < n + tail else n
            w, h = self.cover(f)
            box = {"x": 0, "y": 0, "width": round(w, 2), "height": round(h, 2), "rotation": 0, "opacity": 1}
            if whole == n and have < n + tail:
                whole = n - 1  # the transition needs the last picture for longer than the clip is
            if whole > 0:
                a, total = round(first * rate), int(f["seconds"] * f["fps"])
                self.add({**base, "type": "video", "mediaId": ident, "durationInFrames": whole, "sourceStart": a,
                          "sourceEnd": min(total, a + round(whole * rate)), "sourceDuration": total, "sourceFps": f["fps"], "speed": 1,
                          "sourceWidth": f["width"], "sourceHeight": f["height"], "embeddedAudioMuted": True, "transform": box,
                          "linkedGroupId": f"link-{i['id']}"})
            if whole < n:
                still, _ = self.file(_last_frame(self.base / i["file"], self.folder))
                self.add({**base, "id": f"{i['id']}~tail", "label": f"{i['id']} (last picture)", "type": "image", "mediaId": still,
                          "from": start + whole, "durationInFrames": n - whole, "transform": box})
            return
        path = _plain(i["color"], self.size, self.folder) if i["kind"] == "color" else self.base / i["file"]
        ident, f = self.file(path)
        w, h = self.cover(f)
        points = [{"frame": 0, "zoom": 1, "x": .5, "y": .5}]
        if i["keyframes"]:
            inner = [k["frame"] - skip for k in i["keyframes"] if k["frame"] > skip]
            points = [{"frame": p, **{q: _at(i["keyframes"], p + skip, q) for q in ("zoom", "x", "y")}} for p in (0, *inner)]
        place = [(p["frame"], {"width": w * p["zoom"], "height": h * p["zoom"], "x": (.5 - p["x"]) * self.size[0] * (p["zoom"] - 1),
                               "y": (.5 - p["y"]) * self.size[1] * (p["zoom"] - 1)}) for p in points]
        moves = [_key(i["id"], q, [(f_, v[q]) for f_, v in place]) for q in ("x", "y", "width", "height")] if len(place) > 1 else []
        self.add({**base, "type": "image", "mediaId": ident, "durationInFrames": n, "sourceWidth": f["width"], "sourceHeight": f["height"],
                  "transform": {**{q: round(v, 2) for q, v in place[0][1].items()}, "rotation": 0, "opacity": 1}}, moves)

    def shots(self) -> list[dict]:
        """In the timeline two shots overlap during a transition. In FreeCut they touch, and the transition borrows frames
        from both sides of the cut. It also counts one frame more, on which the change is complete. The picture is the same."""
        shots, joins = timeline.shots_of(self.tl), {(t["from"], t["to"]): t for t in self.tl["transitions"]}
        spans, links = {s["id"]: [s["start"], s["start"] + s["frames"], 0] for s in shots}, []
        for a, b in zip(shots, shots[1:]):
            if t := joins.get((a["id"], b["id"])):
                left = (t["frames"] + 1) // 2
                spans[b["id"]][0] = spans[a["id"]][1] = b["start"] + left
                spans[a["id"]][2] = t["frames"] + 1 - left
                links.append((t, a["id"], b["id"]))
        for s in shots:
            self.shot(s, *spans[s["id"]])
        have = {i["id"] for i in self.items}
        return [{"id": f"join-{a}-{b}", "type": "crossfade", "timing": "linear", "alignment": .5, "trackId": "video",
                 "leftClipId": f"{a}~tail" if f"{a}~tail" in have else a, "rightClipId": b, "durationInFrames": t["frames"] + 1,
                 "presentation": {"dissolve": "dissolve", "fade": "dipToColorDissolve", "slide": "slide"}[t["type"]],
                 **({"direction": SLIDES[t.get("direction", "left")]} if t["type"] == "slide" else {})} for t, a, b in links]

    def text(self, i: dict) -> None:
        s, calm = i["style"], bool(i["attached"])
        size, font, box = s["size"], ImageFont.truetype(str(timeline.font_path(s["font"])), 100), s.get("background")
        pad = box["padding"] if box else 0
        lines = i["text"].split("\n")
        width = i["width"] or max(font.getlength(x) for x in lines) * size / 100 + 4
        if i["width"]:
            lines = timeline.wrap(i["text"], s["font"], size, i["width"]).split("\n") if len(lines) == 1 else lines
        line = (font.getmetrics()[0] / 100 * size + s["spacing"]) / size if calm else timeline.line_ratio(s["font"])
        width, height = width + 2 * pad, len(lines) * line * size + 2 * pad
        left = i["x"] - pad if i["anchor"] == "top-left" else i["x"] - width / 2
        top = i["y"] - height / 2 if i["anchor"] == "middle" else i["y"] - pad
        lift = 0 if calm else _lift(s["font"]) * size
        item = {"id": i["id"], "type": "text", "trackId": self.lane(i["track"], i["start"], i["frames"]), "from": i["start"],
                "durationInFrames": i["frames"], "label": i["text"][:40] or i["id"], "text": "\n".join(lines), "fontFamily": s["font"],
                "fontSize": round(size, 3), "fontWeight": "normal", "fontStyle": "italic" if s["italic"] else "normal",
                "color": _hex(s["color"], s["opacity"]), "textAlign": s["align"], "verticalAlign": "top" if i["anchor"] == "top" else "middle",
                "lineHeight": round(line, 4), "letterSpacing": 0, "textPadding": pad,
                "transform": {"x": round(left + width / 2 - self.size[0] / 2, 2), "y": round(top + height / 2 - self.size[1] / 2 + lift, 2),
                              "width": round(width, 2), "height": round(height, 2), "rotation": 0, "opacity": 1}}
        if i["spans"]:
            gaps, at, words = [], 0, item["text"]  # the space or line break after each part
            for p in i["spans"]:
                at += len(p["text"])
                gaps.append(words[at:at + 1])
                at += 1
            item |= {"spanLayout": "inline", "textSpans": [{"text": p["text"] + gap, "color": p.get("color") or item["color"]}
                                                           for p, gap in zip(i["spans"], gaps)]}
        if box:
            item["backgroundColor"] = _hex(box["color"], box["opacity"])
        if s["outline"]["width"]:
            item["stroke"] = {"width": s["outline"]["width"], "color": s["outline"]["color"]}
        if shade := s.get("shadow"):
            item["textShadow"] = {"offsetX": shade["x"], "offsetY": shade["y"], "blur": shade["blur"], "color": _hex(shade["color"], shade["opacity"])}
        self.add(item, self.motion(i, item))

    def motion(self, i: dict, item: dict) -> list[dict]:
        a, name = i["animation"], i["id"]
        n = min(a.get("frames", 6), i["frames"])
        effect = {"intensity": 1, "order": "forward", "easing": "linear", "seed": 1, "offsetFrames": 0}
        fade = [(0, 0), (n, 1)]
        if a["preset"] in ("pop", "stacked-hook"):
            item["textMotion"] = {"in": {**effect, "presetId": "pop", "unit": "whole-clip", "durationFrames": n, "staggerFrames": 0,
                                         "intensity": round(1 - a.get("from", 70) / 100, 3)}}
        elif a["preset"] == "typewriter":
            item["textMotion"] = {"in": {**effect, "presetId": "typewriter", "unit": "character", "durationFrames": 1,
                                         "staggerFrames": max(1, round(a.get("per_letter", 2)))}}
        elif a["preset"] == "fade":
            return [_key(name, "opacity", fade + ([(i["frames"] - n, 1), (i["frames"], 0)] if a.get("out") else []))]
        elif a["preset"] == "slide":
            dx, dy = {"up": (0, 1), "down": (0, -1), "left": (1, 0), "right": (-1, 0)}[a.get("direction", "up")]
            x, y, d = item["transform"]["x"], item["transform"]["y"], a.get("distance", 80)
            return [_key(name, "opacity", fade), _key(name, "x", [(0, x + dx * d), (n, x)]), _key(name, "y", [(0, y + dy * d), (n, y)])]
        elif i["attached"]:  # comes in together with its shot
            t = next((t for t in self.tl["transitions"] if t["to"] == i["attached"] and t["type"] != "slide"), None)
            if t and next(s for s in self.tl["items"] if s["id"] == i["attached"])["start"] == i["start"]:
                return [_key(name, "opacity", [(0, 0), (t["frames"], 1)])]
        return []

    def sound(self, i: dict) -> None:
        ident, f = self.file(self.base / i["file"])
        rate, total, start = f["fps"] / FPS if f["kind"] == "video" else 1, self.tl["canvas"]["frames"], round(i["start"])
        have = max(1, int(f["seconds"] * FPS - i["in"] + 1e-6))
        want = round(i["frames"]) if i["frames"] is not None else total - start if i["loop"] else have
        want = max(1, min(want, total - start))
        fade, keys = self.tl["master"].get("fade_out"), i["keyframes"]
        parts = [(p, min(have, want - p)) for p in range(0, want, have)] if i["loop"] else [(0, min(want, have))]
        length = int(f["seconds"] * FPS * rate)
        for n, (offset, long) in enumerate(parts):
            name = i["id"] if n == 0 else f"{i['id']}~{n + 1}"
            a, end = round(i["in"] * rate), start + offset + long
            out = i["fade_out"] if n == len(parts) - 1 else 0
            if fade and i["track"] != "music" and end > fade["start"]:  # FreeCut has no fade for the whole mix
                out = max(out, end - max(fade["start"], start + offset))
            points = [(0, _at(keys, offset, "db")), *((k["frame"] - offset, k["db"]) for k in keys if offset < k["frame"] < offset + long),
                      (long, _at(keys, offset + long, "db"))] if keys else []
            self.add({"id": name, "type": "audio", "trackId": self.lane(i["track"], start + offset, long), "from": start + offset,
                      "durationInFrames": long, "label": i["text"][:40] or i["id"], "mediaId": ident, "sourceStart": a,
                      "sourceEnd": min(length, a + round(long * rate)), "sourceDuration": length, "sourceFps": round(FPS * rate, 3), "speed": 1,
                      "volume": max(-EDGE, min(12, i["volume"])), "audioFadeIn": round(i["fade_in"] / FPS, 4) if n == 0 else 0,
                      "audioFadeOut": round(out / FPS, 4), **({"linkedGroupId": f"link-{i['linked']}"} if i["linked"] and n == 0 else {})},
                     [_key(name, "volume", [(p, max(-EDGE, min(12, i["volume"] + db))) for p, db in points])] if points else [])

    def project(self, ident: str, title: str) -> dict:
        joins, (w, h) = self.shots(), self.size
        for i in sorted(self.tl["items"], key=lambda i: (i["start"], i["layer"] if i["kind"] == "text" else 0)):
            if i["kind"] == "text":
                self.text(i)
            elif i["kind"] == "audio":
                self.sound(i)
            elif i["track"] == "overlay":
                self.add({"id": i["id"], "type": "shape", "shapeType": "rectangle", "fillColor": i["color"],
                          "trackId": self.lane("overlay", i["start"], i["frames"]), "from": i["start"], "durationInFrames": i["frames"],
                          "label": i["id"], "transform": {"x": 0, "y": 0, "width": w, "height": h, "rotation": 0, "opacity": i["opacity"]}})
        tracks = []  # FreeCut lists the picture tracks from the front to the back, then the sounds
        for track, kind, name in [t for t in timeline.TRACKS if t[1] != "audio"][::-1] + [t for t in timeline.TRACKS if t[1] == "audio"]:
            count = 1 if track in ("video", "music") else len(self.lanes.get(track, []))
            for n in range(1, count + 1) if kind == "audio" else range(count, 0, -1):
                tracks.append({"id": track if n == 1 else f"{track}~{n}", "name": name if n == 1 else f"{name} {n}",
                               "kind": "audio" if kind == "audio" else "video", "height": 64, "locked": False, "syncLock": True, "visible": True,
                               "muted": False, "solo": False, "volume": 0, "order": len(tracks)})
        return {"id": ident, "name": title[:100] or ident, "description": "", "createdAt": 0, "updatedAt": 0,
                "duration": self.tl["canvas"]["frames"] / FPS, "schemaVersion": SCHEMA,
                "metadata": {"width": w, "height": h, "fps": FPS, "backgroundColor": "#000000"},
                "timeline": {"tracks": tracks, "items": self.items, "transitions": joins, "keyframes": self.keys, "currentFrame": 0,
                             "zoomLevel": 1, "scrollPosition": 0}}


def write(tl: dict, base: Path, folder: Path, ident: str, title: str) -> tuple[dict, dict[str, str]]:
    """(FreeCut project, {media id: file name}). base: the folder the file names start from. folder: the video's own folder."""
    folder.mkdir(parents=True, exist_ok=True)
    w = _Writer(tl, base, folder)
    return w.project(ident, title), w.files


# ---- FreeCut > timeline ----
def _track(ident: str) -> str:
    return ident.split("~")[0]


def music_tracks(project: dict) -> list[str]:
    """The tracks that are left out of the version without music: "Music", and any other track with music in its name."""
    return [t["id"] for t in project["timeline"]["tracks"] if _track(t["id"]) == "music" or re.search(r"musi[ck]", t.get("name", ""), re.I)]


def media_used(project: dict) -> set[str]:
    line = project["timeline"]
    return {i["mediaId"] for part in (line, *(line.get("compositions") or [])) for i in part.get("items") or [] if i.get("mediaId")}


SAME = ("type", "from", "durationInFrames", "mediaId", "sourceStart", "text", "fontFamily", "fontSize", "fontStyle", "color", "textAlign",
        "verticalAlign", "backgroundColor", "stroke", "textShadow", "textMotion", "fillColor", "trackId")
DEFAULT = {"speed": 1, "volume": 0, "audioFadeIn": 0, "audioFadeOut": 0, "fadeIn": 0, "fadeOut": 0, "effects": [], "crop": None, "cornerPin": None}


def _rough(v):
    """Numbers to one decimal, also inside lists: a browser writes 1080 where Python writes 1080.0."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 1) + 0.0
    if isinstance(v, dict):
        return {k: _rough(x) for k, x in v.items()}
    return [_rough(x) for x in v] if isinstance(v, (list, tuple)) else v


def _mark(item: dict, keys: dict) -> str:
    """What an item looks and sounds like, to see whether it was edited. FreeCut adds its own fields when it saves."""
    box = {k: v for k, v in (item.get("transform") or {}).items() if k in ("x", "y", "width", "height", "rotation", "opacity")}
    moves = keys.get(item["id"]) or {}
    moves = [[p["property"], [(k["frame"], k["value"]) for k in p["keyframes"]]]
             for p in (*(moves.get("properties") or []), *(moves.get("vectorProperties") or [])) if p["keyframes"]]
    spans = [(s["text"], s.get("color")) for s in item.get("textSpans") or []]
    return json.dumps(_rough([{k: item.get(k) for k in SAME}, {k: item.get(k) or d for k, d in DEFAULT.items()}, box,
                              sorted(moves, key=str), spans]), sort_keys=True)


def _words(item: dict) -> str:
    return " ".join(("".join(s["text"] for s in item.get("textSpans") or []) or item.get("text") or "").split())


def spread(project: dict, before: dict) -> bool:
    """Every word of a caption is highlighted by an item of its own with the same text. If you correct one of them, the others
    get the same correction. Changes the project; returns whether it did."""
    old = {i["id"]: _words(i) for i in before["timeline"]["items"] if i["type"] == "text"}
    groups: dict[str, list[dict]] = {}
    for i in project["timeline"]["items"]:
        if i["type"] == "text" and i["id"] in old and (m := re.fullmatch(r"(cap-\d+-\d+)-\d+", i["id"])):
            groups.setdefault(m[1], []).append(i)
    changed = False
    for items in groups.values():
        fixed = {_words(i) for i in items if _words(i) != old[i["id"]]}
        if len(fixed) != 1:
            continue
        words = fixed.pop().split()
        for i in items:
            spans = i.get("textSpans") or []
            if _words(i) == " ".join(words) or len(spans) != len(words):
                continue
            for s, word in zip(spans, words):
                s["text"] = word + s["text"][len(s["text"].rstrip()):]
            i["text"], i["label"] = "".join(s["text"] for s in spans), " ".join(words)
            changed = True
    return changed


class _Reader:
    def __init__(self, project: dict, files: dict[str, str], old: dict, before: dict):
        self.p, self.files, self.old, self.before = project["timeline"], files, old, before["timeline"]
        self.size = (project["metadata"]["width"], project["metadata"]["height"])
        self.tracks = {t["id"]: t for t in self.p["tracks"]}
        self.keys = {k["itemId"]: k for k in self.p.get("keyframes") or []}
        old_keys = {k["itemId"]: k for k in self.before.get("keyframes") or []}
        self.was = {i["id"]: _mark(i, old_keys) for i in self.before["items"]}
        self.now = {i["id"]: _mark(i, self.keys) for i in self.p["items"]}
        self.notes: list[str] = []

    def note(self, item: dict, what: str) -> None:
        self.notes.append(f"{item.get('label') or item['id']}: {what}")

    def points(self, item: dict, name: str) -> list[tuple[int, float]]:
        k = self.keys.get(item["id"]) or {}
        for v in k.get("vectorProperties") or []:
            pair = {"position": ("x", "y"), "scale": ("width", "height")}.get(v["property"], ())
            if name in pair and v["keyframes"]:
                return [(p["frame"], p["value"]["xy"[pair.index(name)]]) for p in v["keyframes"]]
        return next(([(p["frame"], p["value"]) for p in q["keyframes"]] for q in k.get("properties") or [] if q["property"] == name), [])

    def unchanged(self, first: str) -> bool:
        """Also true for what write() split: a clip and its last picture, or the rounds of a loop."""
        was, now = ({i: m for i, m in ids.items() if i == first or i.startswith(first + "~")} for ids in (self.was, self.now))
        return first in was and was == now

    def extras(self, i: dict) -> None:
        for field, what in (("effects", "an effect"), ("crop", "a crop"), ("cornerPin", "a corner pin"), ("fadeIn", "a fade in"),
                            ("fadeOut", "a fade out")):
            if i.get(field):
                self.note(i, what)
        if (i.get("speed") or 1) != 1:
            self.note(i, f"speed {i['speed']:g}")
        if (i.get("transform") or {}).get("rotation"):
            self.note(i, "rotation")

    def shots(self, items: list[dict]) -> tuple[list[dict], list[dict]]:
        def mark(joins: list[dict]) -> list:
            return sorted([t["leftClipId"], t["rightClipId"], t["durationInFrames"], t.get("presentation") or "", t.get("direction") or ""] for t in joins)
        ids = {i["id"] for i in items}
        joins = [t for t in self.p.get("transitions") or [] if t["leftClipId"] in ids and t["rightClipId"] in ids]
        first = {i["id"] for i in self.before["items"] if i["trackId"] == "video"}
        if first == ids and all(self.was[i] == self.now[i] for i in ids) and mark(joins) == mark(self.before.get("transitions") or []):
            return timeline.shots_of(self.old), self.old["transitions"]
        out, links = {}, []
        for i in items:
            name = self.files.get(i.get("mediaId", ""))
            if i["type"] not in ("video", "image") or not name:
                self.note(i, f"a {i['type']} on the track with the shots")
                continue
            start, n = i["from"], i["durationInFrames"]
            if i["type"] == "video":
                out[i["id"]] = timeline.shot(i["id"], "clip", start, n, file=name, clip_in=self.begins(i))
                if self.points(i, "width") or self.points(i, "x"):
                    self.note(i, "movement of a video clip")
            elif m := re.fullmatch(r"color-([0-9a-f]{6})\.png", name.rsplit("/", 1)[-1]):
                out[i["id"]] = timeline.shot(i["id"], "color", start, n, color=f"#{m[1]}")
            else:
                out[i["id"]] = timeline.shot(i["id"], "still", start, n, file=name, keyframes=self.zoom(i))
            self.extras(i)
        for t in joins:
            a, b, d = out.get(t["leftClipId"]), out.get(t["rightClipId"]), t["durationInFrames"]
            left, d = int(d * t.get("alignment", .5)), max(1, d - 1)
            if not a or not b or left > b["start"] or b["kind"] == "clip" and left > b["in"]:
                continue
            look = t.get("presentation") or "fade"
            kind = {"fade": "dissolve", "dissolve": "dissolve", "dipToColorDissolve": "fade", "slide": "slide"}.get(look)
            if not kind:
                self.notes.append(f"Transition {look}: written as a dissolve")
            a["frames"] += d - left
            b["start"], b["frames"] = b["start"] - left, b["frames"] + left
            if b["kind"] == "clip":
                b["in"] = round(b["in"] - left, 4)
            b["keyframes"] = [{**k, "frame": k["frame"] + left} for k in b["keyframes"]]
            links.append({"from": a["id"], "to": b["id"], "type": kind or "dissolve", "frames": d,
                          **({"direction": next((k for k, v in SLIDES.items() if v == t.get("direction")), "left")} if kind == "slide" else {})})
        return sorted(out.values(), key=lambda s: s["start"]), links

    def begins(self, i: dict) -> float:
        return round(i.get("sourceStart", 0) * FPS / (i.get("sourceFps") or FPS), 4)

    def zoom(self, i: dict) -> list[dict]:
        """The size and place of a picture as zoom keyframes."""
        (w, h), box = self.size, i.get("transform") or {}
        f = facts(self.base / self.files[i["mediaId"]])
        wide = f["width"] * max(w / f["width"], h / f["height"])
        lines = {q: self.points(i, q) or [(0, box.get(q, d))] for q, d in (("width", wide), ("x", 0), ("y", 0))}
        keys = []
        for frame in sorted({p for line in lines.values() for p, _ in line}):
            v = {q: _at([{"frame": p, "v": x} for p, x in line], frame, "v") for q, line in lines.items()}
            z = max(1.0, v["width"] / wide)
            spot = {q: round(min(1, max(0, .5 - v[q] / (side * (z - 1)))), 4) if z > 1.001 else .5 for q, side in (("x", w), ("y", h))}
            keys.append({"frame": frame, "zoom": round(z, 6), **spot})
        if len(keys) == 1:
            return [*keys, {**keys[0], "frame": i["durationInFrames"]}] if keys[0]["zoom"] > 1.001 else []
        return keys

    def text(self, i: dict, track: str) -> dict:
        prev = next((o for o in self.old["items"] if o["id"] == i["id"] and o["kind"] == "text"), None)
        box, size, font = i.get("transform") or {}, i.get("fontSize") or 60, i.get("fontFamily") or "Montserrat ExtraBold"
        if font not in timeline.FONT_FILES:
            self.note(i, f"font {font}")
            font = "Montserrat ExtraBold"
        ink, see = _colour(i.get("color"))
        stroke, shade, back, align = i.get("stroke") or {}, i.get("textShadow"), i.get("backgroundColor"), i.get("textAlign") or "center"
        shadow = behind = None
        if shade:
            c, o = _colour(shade["color"], "#000000")
            shadow = {"x": shade["offsetX"], "y": shade["offsetY"], "blur": shade["blur"], "color": c, "opacity": round(o, 3)}
        pad = i.get("textPadding", 0)
        if back:
            c, o = _colour(back, "#000000")
            behind = {"color": c, "opacity": round(o, 3), "padding": pad}
        w, h = box.get("width") or self.size[0], box.get("height") or size
        x = self.size[0] / 2 + box.get("x", 0)
        y = self.size[1] / 2 + box.get("y", 0) - (0 if prev and prev["attached"] else _lift(font) * size)
        anchor = "middle"
        if align == "left":
            anchor, x, y = "top-left", x - w / 2 + pad, y - h / 2 + pad
        elif i.get("verticalAlign") == "top":
            anchor, y = "top", y - h / 2 + pad
        look = timeline.style(font, size, ink, opacity=round(see * box.get("opacity", 1), 3), outline=stroke.get("width", 0),
                              outline_color=_colour(stroke.get("color"), "#000000")[0], shadow=shadow, background=behind, align=align,
                              spacing=prev["style"]["spacing"] if prev else 10, italic=i.get("fontStyle") == "italic")
        spans = []
        for s in i.get("textSpans") or []:
            c = _colour(s.get("color"), ink)[0]
            if s["text"].strip():
                spans.append({"text": s["text"].strip(), **({"color": c} if c.lower() != ink.lower() else {})})
        self.extras(i)
        return timeline.text(i["id"], track, i["from"], i["from"] + i["durationInFrames"], _words(i) if spans else i.get("text", ""), look,
                             round(x, 1), round(y, 1), width=None if prev and prev["width"] is None else round(w - 2 * pad, 1), anchor=anchor,
                             spans=spans, group=prev["group"] if prev else "", layer=prev["layer"] if prev else 1, animation=self.animation(i))

    def animation(self, i: dict) -> dict:
        motion = i.get("textMotion") or {}
        if motion.get("out") or motion.get("loop"):
            self.note(i, "a text animation at the end or all the time")
        if come := motion.get("in"):
            if come["presetId"] == "typewriter":
                return {"preset": "typewriter", "per_letter": come["staggerFrames"]}
            if come["presetId"] == "pop":
                return {"preset": "pop", "frames": come["durationFrames"], "from": max(0, round(100 * (1 - come.get("intensity", 1))))}
            self.note(i, f"text animation {come['presetId']}")
            return {"preset": "fade", "frames": come["durationFrames"]}
        see = self.points(i, "opacity")
        return {"preset": "fade", "frames": see[1][0]} if len(see) > 1 and see[0][1] < see[1][1] else {"preset": "none"}

    def sound(self, i: dict, track: str) -> dict:
        volume, whole = i.get("volume", 0), self.tracks.get(i["trackId"], {}).get("volume") or 0
        self.extras({**i, "transform": None})
        return timeline.sound(i["id"], track, i["from"], self.files[i["mediaId"]], clip_in=self.begins(i), frames=i["durationInFrames"],
                              volume=round(volume + whole, 2), fade_in=round((i.get("audioFadeIn") or 0) * FPS, 2),
                              fade_out=round((i.get("audioFadeOut") or 0) * FPS, 2), words=i.get("label", "") if track == "voice" else "",
                              keyframes=[{"frame": f, "db": round(v - volume, 2)} for f, v in self.points(i, "volume")])

    def read(self, base: Path) -> tuple[dict, list[str]]:
        self.base = base
        solo = {t["id"] for t in self.p["tracks"] if t.get("solo")}
        off = {t["id"] for t in self.p["tracks"] if (t["muted"] if t.get("kind") == "audio" else not t["visible"]) or solo and t["id"] not in solo}
        live = [i for i in self.p["items"] if i["trackId"] not in off]
        songs, old = set(music_tracks({"timeline": self.p})), {i["id"]: i for i in self.old["items"]}
        items, joins = self.shots([i for i in live if i["trackId"] == "video"])
        items = list(items)
        for i in sorted((i for i in live if i["trackId"] != "video"), key=lambda i: i["from"]):
            track, origin = _track(i["trackId"]), _track(i["id"])
            if origin in old and self.unchanged(origin):
                if i["id"] == origin:
                    items.append(old[origin])
            elif i["type"] == "text":
                items.append(self.text(i, track if track in ("end", "captions", "hook", "label") else "hook"))
            elif i["type"] == "audio" and i.get("mediaId") in self.files:
                items.append(self.sound(i, "music" if i["trackId"] in songs else track if track in ("voice", "ambient") else "sfx"))
            elif i["type"] == "shape" and i.get("shapeType") == "rectangle" and (i.get("transform") or {}).get("width", 0) >= self.size[0]:
                items.append({"id": i["id"], "track": "overlay", "kind": "color", "start": i["from"], "frames": i["durationInFrames"],
                              "color": _colour(i.get("fillColor"), "#000000")[0], "opacity": round(i["transform"].get("opacity", 1), 3)})
            else:
                self.note(i, f"a {i['type']}")
        if self.p.get("compositions"):
            self.notes.append("Compound clips")
        shots = {i["id"] for i in items if i["track"] == "video"}
        items = [{**i, "attached": ""} if i["kind"] == "text" and i["attached"] and i["attached"] not in shots else i for i in items]
        total, master = max((i["from"] + i["durationInFrames"] for i in live), default=0), dict(self.old["master"])
        if fade := master.get("fade_out"):
            master["fade_out"] = {"start": max(0, total - fade["frames"]), "frames": fade["frames"]}
        return timeline.new(*self.size, total, items, joins, master), list(dict.fromkeys(self.notes))


def read(project: dict, files: dict[str, str], old: dict, before: dict, base: Path) -> tuple[dict, list[str]]:
    """(timeline, what only the FreeCut project can describe). old, before: the timeline and the project before this edit;
    everything that was not touched stays exactly as it was."""
    try:
        return _Reader(project, files, old, before).read(base)
    except (KeyError, TypeError, AttributeError, IndexError) as err:
        raise ValueError(f"The editor sent a project the app cannot read ({type(err).__name__}: {err}).") from err


def same(a: dict, b: dict) -> bool:
    """Whether two projects give the same video. FreeCut also saves things that do not matter here, such as the scroll position."""
    def core(p: dict) -> list:
        line = p["timeline"]
        keys = {k["itemId"]: k for k in line.get("keyframes") or []}
        rows = [[t["id"], t.get("name"), bool(t["muted"]), bool(t["visible"]), bool(t.get("solo")), t.get("volume") or 0, t["order"]] for t in line["tracks"]]
        joins = [[t["leftClipId"], t["rightClipId"], t["durationInFrames"], t.get("presentation") or "", t.get("direction") or ""]
                 for t in line.get("transitions") or []]
        return [sorted(_mark(i, keys) for i in line["items"]), sorted(rows, key=str), sorted(joins), line.get("compositions") or [],
                line.get("masterBusDb") or 0, line.get("busAudioEq")]
    return core(a) == core(b)
