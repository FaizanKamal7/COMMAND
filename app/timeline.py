"""The timeline of a video: one JSON file that says what is shown and heard when. It is the single source of truth: the
app renders from it (render.py) and the browser editor opens it (freecut.py). Nothing in here calls an AI.

Saved as videos/<run id>/v0001.json, v0002.json, ... next to the media files. A version is never overwritten.

Units: frames for time, canvas pixels for sizes and positions, the em size for fonts, decibels for volume. Pictures and
texts start and end on whole frames. Sounds may use fractions of a frame, so a voice line keeps its exact start.

    canvas       width, height, fps, frames (the total length)
    tracks       id, kind (video, overlay, text, audio), name; drawn from first to last
    items        one per shot, text, or sound, each on a track
    transitions  from, to, type (dissolve, fade, slide), frames, direction; the two items overlap by that many frames.
                 Two shots without a transition are a plain cut
    master       lufs, fade_out {start, frames}"""
import json
import math
import re
import struct
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FORMAT = 1
FPS = 30
FONTS = Path(__file__).parent / "static" / "fonts"
FONT_FILES = {"Montserrat ExtraBold": "Montserrat-ExtraBold.ttf", "Montserrat Medium Italic": "Montserrat-MediumItalic.ttf",
              "Lora SemiBold": "Lora-SemiBold.ttf"}
KINDS = {"video": ("still", "clip", "color"), "overlay": ("color",), "text": ("text",), "audio": ("audio",)}
TRANSITIONS = ("dissolve", "fade", "slide")
ANIMATIONS = ("none", "pop", "fade", "slide", "typewriter", "stacked-hook")
TRACKS = [("video", "video", "Shots"), ("overlay", "overlay", "Overlays"), ("end", "text", "End card"),
          ("captions", "text", "Captions"), ("hook", "text", "Hook text"), ("label", "text", "Label"),
          ("voice", "audio", "Voice"), ("ambient", "audio", "Room sound"), ("sfx", "audio", "Sound effects"),
          ("music", "audio", "Music")]


# ---- time ----
def _ms(frame: int) -> int:
    """The time ffmpeg gives the subtitle renderer for a frame."""
    return int(frame * (1 / FPS) * 1000)


def first_frame(seconds: float) -> int:
    """The first frame that shows a text which starts at this time."""
    ms = max(0, round(seconds * 100)) * 10
    n = max(0, ms * FPS // 1000 - 1)
    while _ms(n) < ms:
        n += 1
    return n


def centiseconds(frame: int) -> int:
    """The subtitle time that makes a text start (or stop) exactly at this frame."""
    return _ms(frame) // 10


# ---- fonts ----
def font_path(name: str) -> Path:
    return FONTS / FONT_FILES.get(name, FONT_FILES["Montserrat ExtraBold"])


@lru_cache
def line_ratio(name: str) -> float:
    """Subtitle renderers count a font's line height as its size; this is that height for a font of em size 1."""
    data = font_path(name).read_bytes()
    tables = {data[12 + 16 * i:16 + 16 * i]: struct.unpack(">I", data[20 + 16 * i:24 + 16 * i])[0]
              for i in range(struct.unpack(">H", data[4:6])[0])}
    em = struct.unpack(">H", data[tables[b"head"] + 18:tables[b"head"] + 20])[0]
    up, down = struct.unpack(">HH", data[tables[b"OS/2"] + 74:tables[b"OS/2"] + 78])
    return (up + down) / em


# ---- pieces ----
def style(font: str, size: float, color: str = "#FFFFFF", *, opacity: float = 1.0, outline: float = 0, outline_color: str = "#000000",
          shadow: dict | None = None, background: dict | None = None, align: str = "center", spacing: float = 10,
          italic: bool = False) -> dict:
    return {"font": font, "size": size, "color": color, "opacity": opacity, "italic": italic, "align": align, "spacing": spacing,
            "outline": {"width": outline, "color": outline_color}, "shadow": shadow, "background": background}


def text(item_id: str, track: str, start: int, end: int, words: str, look: dict, x: float, y: float, *, width: float | None = None,
         anchor: str = "middle", spans: list[dict] | None = None, group: str = "", layer: int = 0, attached: str = "",
         animation: dict | None = None) -> dict:
    """anchor: middle (x, y is the centre), top (centre of the upper edge) or top-left. attached: the shot this text belongs to;
    it moves and dissolves together with that shot."""
    return {"id": item_id, "track": track, "kind": "text", "start": start, "frames": max(1, end - start), "text": words,
            "spans": spans or [], "style": look, "x": x, "y": y, "width": width, "anchor": anchor, "group": group, "layer": layer,
            "attached": attached, "animation": animation or {"preset": "none"}}


def sound(item_id: str, track: str, start: float, file: str, *, clip_in: float = 0, frames: float | None = None, volume: float = 0,
          fade_in: float = 0, fade_out: float = 0, loop: bool = False, keyframes: list[dict] | None = None, words: str = "",
          linked: str = "") -> dict:
    """frames None: the whole file. keyframes: [{frame, db}] counted from the item's start, on top of volume."""
    return {"id": item_id, "track": track, "kind": "audio", "start": start, "frames": frames, "file": file, "in": clip_in,
            "volume": volume, "fade_in": fade_in, "fade_out": fade_out, "loop": loop, "keyframes": keyframes or [], "text": words,
            "linked": linked}


def shot(item_id: str, kind: str, start: int, frames: int, *, file: str = "", clip_in: float = 0, keyframes: list[dict] | None = None,
         color: str = "") -> dict:
    """keyframes (stills): [{frame, zoom, x, y}] counted from the shot's start. x, y: 0 to 1, which part of the picture is
    shown when it is zoomed in; 0.5 is the middle."""
    return {"id": item_id, "track": "video", "kind": kind, "start": start, "frames": frames, "file": file, "in": clip_in,
            "keyframes": keyframes or [], "color": color}


def ken_burns(zoom: str, frames: int, amount: float, pan: float) -> list[dict]:
    a, b = {"in": ((1, .5), (1 + amount, .5)), "out": ((1 + amount, .5), (1, .5)), "pan_left": ((pan, 1), (pan, 0)),
            "pan_right": ((pan, 0), (pan, 1))}.get(zoom, ((1, .5), (1 + amount, .5)))
    return [{"frame": f, "zoom": round(z, 6), "x": x, "y": .5} for f, (z, x) in ((0, a), (frames, b))]


def duck(voices: list[dict], music_start: float, music_frames: float, db: float = -12, attack: int = 6, release: int = 12) -> list[dict]:
    """Volume keyframes that lower the music while someone speaks. voices: sound items with a known length."""
    talk: list[list[float]] = []
    for a, b in sorted((v["start"] - music_start, v["start"] - music_start + v["frames"]) for v in voices if v["frames"]):
        if talk and a - talk[-1][1] <= attack + release:
            talk[-1][1] = max(b, talk[-1][1])
        else:
            talk.append([a, b])
    keys = [{"frame": 0, "db": 0}]
    for a, b in talk:
        for f, v in ((a - attack, 0), (a, db), (b, db), (b + release, 0)):
            f = round(min(max(f, 0), music_frames), 2)
            if f > keys[-1]["frame"]:
                keys.append({"frame": f, "db": v})
            else:
                keys[-1]["db"] = v
    return keys


HOOK_SIZES = {"big": 1.6, "italic": 1.25, "small": 0.7, "medium": 1.0}


def stacked_hook(words: list[dict], end: int, *, font: str = "Montserrat ExtraBold", size: float = 64, x: float = 90, y: float = 1010,
                 row_chars: int = 14, color: str = "#FFFFFF", animation: dict | None = None, fonts: dict[str, str] | None = None,
                 width: float | None = None, height: float | None = None, outline: float = 0) -> list[dict]:
    """Words that appear one by one and stay, stacked in rows of mixed sizes. words: [{text, weight, start}] (start in frames).
    y is the middle of the block. Every word is its own text item. fonts: another font for a weight. width, height: the most
    room there is; a block that needs more gets smaller letters."""
    face = lambda w: (fonts or {}).get(w.get("weight", "small"), font)  # noqa: E731
    rows: list[list[dict]] = []
    for w in words:
        if rows and sum(len(q["text"]) + 1 for q in rows[-1]) + len(w["text"]) <= row_chars and w.get("weight") != "big":
            rows[-1].append(w)
        else:
            rows.append([w])
    em = lambda w: size * HOOK_SIZES.get(w.get("weight", "small"), 1)  # noqa: E731
    if width or height:
        long = max(sum(ImageFont.truetype(str(font_path(face(w))), 100).getlength(w["text"]) * em(w) / 100 + size * .28 for w in row) for row in rows)
        size *= min(1, (width or long) / long, (height or 1e9) / sum(max(map(em, row)) * 1.12 for row in rows))
    heights = [max(map(em, row)) * 1.12 for row in rows]
    top, out = y - sum(heights) / 2, []
    for row, height in zip(rows, heights):
        left = x
        for w in row:
            wide = ImageFont.truetype(str(font_path(face(w))), round(em(w))).getlength(w["text"])
            look = style(face(w), em(w), color, italic=w.get("weight") == "italic" and "Italic" not in face(w), outline=outline,
                         shadow={"x": 0, "y": 3, "blur": 6, "color": "#000000", "opacity": .6})
            out.append(text(f"hook-{len(out) + 1}", "hook", w["start"], end, w["text"], look, round(left + wide / 2, 1),
                            round(top + height / 2, 1), group="hook", layer=1,
                            animation={"preset": "stacked-hook", "frames": 5, **(animation or {})}))
            left += wide + size * .28
        top += height
    return out


# ---- the whole timeline ----
def new(width: int, height: int, frames: int, items: list[dict], transitions: list[dict], master: dict) -> dict:
    used = {i["track"] for i in items}
    return {"format": FORMAT, "canvas": {"width": width, "height": height, "fps": FPS, "frames": frames},
            "tracks": [{"id": i, "kind": k, "name": n} for i, k, n in TRACKS if i in used],
            "items": items, "transitions": transitions, "master": master}


def end_of(item: dict) -> float:
    return item["start"] + (item["frames"] or 0)


def problems(tl: dict) -> list[str]:
    """Why a timeline cannot be rendered. Empty if it is fine."""
    try:
        return _problems(tl)
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        return [f"The timeline is damaged ({type(err).__name__}: {err})."]


def _problems(tl: dict) -> list[str]:
    out, canvas = [], tl["canvas"]
    if tl["format"] != FORMAT:
        return [f"Unknown timeline format {tl['format']}."]
    if canvas["fps"] != FPS or not all(isinstance(canvas[k], int) and 100 <= canvas[k] <= 4096 and canvas[k] % 2 == 0
                                       for k in ("width", "height")) or not 1 <= canvas["frames"] <= FPS * 600:
        out.append("The canvas needs even sizes, 30 frames per second and at most 10 minutes.")
    tracks = {t["id"]: t["kind"] for t in tl["tracks"]}
    items = {i["id"]: i for i in tl["items"]}
    if len(items) != len(tl["items"]):
        out.append("Two items have the same id.")
    for i in tl["items"]:
        name, whole = i["id"], i["kind"] != "audio"
        if i["kind"] not in KINDS.get(tracks.get(i["track"], ""), ()):
            out.append(f"{name}: a {i['kind']} item cannot be on track {i['track']}.")
        numbers = [i["start"], *([i["frames"]] if whole or i["frames"] is not None else [])]
        if any(isinstance(n, bool) or not isinstance(n, int if whole else (int, float)) or not math.isfinite(n) for n in numbers) \
                or i["start"] < 0 or (i["frames"] is not None and i["frames"] <= 0):
            out.append(f"{name}: start and length must be positive frame numbers.")
        if i["kind"] in ("still", "clip", "audio") and (not i["file"] or Path(i["file"]).is_absolute() or ".." in Path(i["file"]).parts):
            out.append(f"{name}: the file must be inside the app's file folder.")
        if i["kind"] == "color" and not re.fullmatch(r"#[0-9A-Fa-f]{6}", i["color"]):
            out.append(f"{name}: unknown colour.")
        if i["kind"] == "text":
            colours = [i["style"]["color"], i["style"]["outline"]["color"], *(s["color"] for s in i["spans"] if s.get("color")),
                       *(i["style"][k]["color"] for k in ("shadow", "background") if i["style"].get(k))]
            if not all(re.fullmatch(r"#[0-9A-Fa-f]{6}", c) for c in colours):
                out.append(f"{name}: unknown colour.")
            if i["animation"]["preset"] not in ANIMATIONS:
                out.append(f"{name}: unknown animation {i['animation']['preset']}.")
            if i["attached"] and i["attached"] not in items:
                out.append(f"{name}: belongs to a shot that is gone.")
    joins = {(t["from"], t["to"]): t for t in tl["transitions"]}
    shots = shots_of(tl)
    if not shots:
        out.append("There is no shot.")
    for a, b in zip(shots, shots[1:]):
        t, overlap = joins.pop((a["id"], b["id"]), None), end_of(a) - b["start"]
        if t and (t["type"] not in TRANSITIONS or t["frames"] != overlap or not 0 < overlap < min(a["frames"], b["frames"])):
            out.append(f"The transition {a['id']} > {b['id']} does not fit the shots.")
        elif not t and overlap > 0:
            out.append(f"{a['id']} and {b['id']} overlap without a transition.")
    if joins:
        out.append("A transition needs two shots that follow each other.")
    return out


def shots_of(tl: dict) -> list[dict]:
    return sorted((i for i in tl["items"] if i["track"] == "video"), key=lambda i: i["start"])


# ---- versions ----
VERSION = re.compile(r"v(\d{4,})\.json")


def versions(folder: Path) -> list[int]:
    return sorted(int(m[1]) for p in folder.glob("v*.json") if (m := VERSION.fullmatch(p.name)))


def load(folder: Path, version: int | None = None) -> dict:
    """A saved version; without a number, the newest."""
    known = versions(folder)
    if not known or (version is not None and version not in known):
        raise LookupError("This video has no such timeline.")
    return json.loads((folder / f"v{version or known[-1]:04d}.json").read_text(encoding="utf-8"))


def save(folder: Path, tl: dict, info: dict) -> int:
    """Write a new version and return its number. info: where it came from and the finished files, kept under "version"."""
    if bad := problems(tl):
        raise ValueError(" ".join(bad[:5]))
    folder.mkdir(parents=True, exist_ok=True)
    while True:
        number = (versions(folder) or [0])[-1] + 1
        data = json.dumps({**tl, "version": {**info, "number": number}}, ensure_ascii=False, indent=1)
        try:
            with (folder / f"v{number:04d}.json").open("x", encoding="utf-8") as f:
                f.write(data)
            return number
        except FileExistsError:  # saved from two windows at once
            continue


# ---- the old one-clip videos (media.cut), described as a timeline ----
def single_take(front: str | None, source: str, seconds: float, has_sound: bool, lines: list[str], name: str, question: str) -> dict:
    """The same picture that media.add_intro and media.cut make: an optional opening picture, the clip or picture, the lines
    one after the other, then the last frame darkened with the shop name."""
    from . import media
    w, h = media.SIZE
    is_still, items, start = source.lower().endswith((".jpg", ".png")), [], 0
    slow = lambda n: [{"frame": 0, "zoom": 1.0, "x": .5, "y": .5}, {"frame": n, "zoom": round(1 + .0005 * n, 6), "x": .5, "y": .5}]  # noqa: E731
    if front:
        start = round(media.INTRO * FPS)
        items.append(shot("intro", "still", 0, start, file=front, keyframes=slow(start)))
    n, hold = round(min(seconds, 15.0 - start / FPS) * FPS), round(media.END_CARD * FPS)
    items.append(shot("clip", "still" if is_still else "clip", start, n + hold, file=source, keyframes=slow(n + hold) if is_still else []))
    body = start + n
    if has_sound:
        items.append(sound("clip-sound", "ambient", start, source, frames=n, fade_out=.8 * FPS, linked="clip"))
    look = dict(outline=3, outline_color="#140C08", spacing=14)
    step = body / FPS / max(len(lines), 1)
    for i, line in enumerate(lines):
        a, b = first_frame(i * step + .15), first_frame((i + 1) * step - .1)
        items.append(text(f"line-{i + 1}", "captions", a, max(a + 1, b), line, style("Lora SemiBold", 52, **look), w / 2, 300, width=560))
    items.append({"id": "end-shade", "track": "overlay", "kind": "color", "start": body, "frames": hold, "color": "#0F0A08", "opacity": .8})
    items.append(text("end-shop", "end", body, body + hold, name, style("Lora SemiBold", 62, spacing=14), w / 2, 560, width=560))
    if question:
        items.append(text("end-question", "end", body, body + hold, question, style("Lora SemiBold", 36, "#F0D9BD"), w / 2, 690, width=560))
    return new(w, h, body + hold, items, [], {"lufs": None, "fade_out": None})


def wrap(words: str, font: str, size: float, width: float) -> str:
    """Line breaks for a text, the way the end card and the old videos break it."""
    from . import media
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    return media._wrap(draw, words, ImageFont.truetype(str(font_path(font)), max(10, int(size))), int(width))


def flat(file: str, seconds: float, size: tuple[int, int], has_sound: bool) -> dict:
    """A finished video as one single clip: for videos made before timelines were kept."""
    n = max(1, int(seconds * FPS))
    sounds = [sound("clip-sound", "voice", 0, file, frames=n, linked="clip")] if has_sound else []
    return new(*size, n, [shot("clip", "clip", 0, n, file=file), *sounds], [], {"lufs": -14, "fade_out": None})
