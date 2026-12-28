"""Multi-scene editing on this computer, free: Ken Burns stills, trimmed clips, word-by-word captions, hook text,
a small label, the end card, voice and room sound mixed to about -14 LUFS. Renders 1080x1920 (540x960 for previews).

build() writes everything down as a timeline (timeline.py) and render.py makes the video from it.

The single_take style keeps using media.cut(); nothing here changes it."""
import difflib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg
from PIL import ImageFont

from . import media, timeline, tts

FPS = 30
FONTS = Path(__file__).parent / "static" / "fonts"
ZOOM = 0.08       # Ken Burns: 1.00 -> 1.08 over the scene
SLOW_ZOOM = 0.05  # "very slow" scenes such as the engraving close-up
PAN_ZOOM = 1.06   # a pan crops 6% and slides across


@dataclass
class Segment:
    kind: str            # still or clip
    file: Path
    seconds: float
    zoom: str = "in"     # in, out, pan_left, pan_right (stills)
    clip_in: float = 0.0
    mute: bool = False   # clips: drop the clip's own room sound
    slow: bool = False


@dataclass
class Voice:
    start: float         # seconds from the start of the video
    file: Path           # WAV
    text: str
    caption_y: float | None = None  # share of the height for this line's captions; None = middle of the screen
    caption_mode: str = ""          # "": groups of words; single_word, kinetic_hook (needs hook_words) or none


def _run(args: list[str], cwd: Path | None = None) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    run = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *args], cwd=cwd, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=flags)
    if run.returncode:
        raise ValueError("The video could not be edited: " + run.stderr.strip()[-400:])
    return run.stderr


def frames(seconds: float) -> int:
    return max(1, round(seconds * FPS))


ENCODE = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS)]


def clip(src: Path, out: Path, seconds: float, clip_in: float, size: tuple[int, int], preview: bool = False) -> None:
    """The chosen part of a clip, scaled up with lanczos. A clip that is too short holds its last frame."""
    w, h = size
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},fps={FPS},setsar=1,"
          f"tpad=stop_mode=clone:stop_duration={seconds:.2f},format=yuv420p")
    _run(["-ss", f"{clip_in:.2f}", "-i", str(src), "-vf", vf, "-frames:v", str(frames(seconds)), "-an", *ENCODE,
          "-preset", "ultrafast" if preview else "veryfast", "-crf", "18", str(out)])


# ---- captions (ASS subtitles, rendered by libass inside ffmpeg) ----
def _ass_colour(hex_colour: str, alpha: int = 0) -> str:
    c = hex_colour.lstrip("#")
    return f"&H{alpha:02X}{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def _t(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def word_times(text: str, start: float, seconds: float) -> list[tuple[float, float, str]]:
    """Split a spoken line's time across its words, in proportion to their length."""
    words = text.split()
    if not words:
        return []
    weights = [len(w) + 1 for w in words]
    total, out, t = sum(weights), [], start
    for word, weight in zip(words, weights):
        d = seconds * weight / total
        out.append((t, t + d, word))
        t += d
    return out


def chunks(timed: list[tuple[float, float, str]], max_words: int) -> list[list[tuple[float, float, str]]]:
    """Groups of at most max_words that are on screen together; a group also ends after . ? : or !"""
    groups, cur = [], []
    for item in timed:
        cur.append(item)
        if len(cur) >= max_words or item[2][-1:] in ".?!:…":
            groups.append(cur)
            cur = []
    return groups + ([cur] if cur else [])


def hook_times(words: list[dict], timed: list[tuple[float, float, str]]) -> tuple[list[dict], int]:
    """When each word of the hook appears, in seconds, and how many spoken words it covers. A hook that is what the voice says
    first follows the voice. Any other hook (then 0 words are covered) builds up within 1.2 seconds."""
    single = [{"text": w, "weight": h["weight"]} for h in words for w in h["text"].split()]
    plain = lambda text: re.sub(r"\W", "", text).lower()  # noqa: E731
    blocks = difflib.SequenceMatcher(None, [plain(w["text"]) for w in single], [plain(w) for *_, w in timed], autojunk=False).get_matching_blocks()
    said = {b.a + i: b.b + i for b in blocks for i in range(b.size)}
    if timed and single and len(said) >= .6 * len(single) and min(said.values()) <= 1:
        for i, w in enumerate(single):
            w["start"] = timed[said[i]][0] if i in said else single[i - 1]["start"] + .1 if i else timed[0][0]
        return single, max(said.values()) + 1
    begin = timed[0][0] if timed else 0
    return [{**w, "start": begin + 1.2 * i / len(single)} for i, w in enumerate(single)], 0


def _hook_and_words(n: int, start: float, seconds: float, text: str, y: int, mode: str, hook_words: list[dict] | None, style: dict,
                    size: tuple[int, int]) -> list[dict]:
    """One spoken line with one word on screen at a time; for the hook, first the words that build up in rows."""
    (w, h), font, first = size, "Montserrat ExtraBold", timeline.first_frame
    timed, items, x = word_times(text, start, seconds), [], (0.06 * w + (1 - style["safe_right"]) * w) / 2
    if mode == "kinetic_hook" and hook_words:
        words, covered = hook_times(hook_words, timed)
        end = first(timed[covered][0] if 0 < covered < len(timed) else start + seconds)
        words = [{**x, "text": _esc(x["text"]), "start": min(first(x["start"]), end - 1)} for x in words]
        items = timeline.stacked_hook(words, end, size=style.get("kinetic_size", 78), x=0.08 * w, y=y, row_chars=16, color=style["colour"],
                                      fonts=style.get("kinetic_fonts"), width=(0.92 - style["safe_right"]) * w, height=0.34 * h, outline=2)
        timed, y = timed[covered:], y if covered else int(0.74 * h)
    for i, (a, b, word) in enumerate(timed, 1):
        begin, end, shown = first(a), first(b), _esc(word).rstrip(".,;:")
        if end > begin and re.search(r"\w", shown):
            px = style.get("word_size", 96)
            px *= min(1, 0.78 * w / ImageFont.truetype(str(timeline.font_path(font)), px).getlength(shown))
            look = timeline.style(font, px, style["colour"], outline=style.get("word_outline", 2),
                                  shadow={"x": 0, "y": 4, "blur": 8, "color": "#000000", "opacity": .75})
            items.append(timeline.text(f"cap-{n}-{i}", "captions", begin, end, shown, look, x, y, group=f"cap-{n}"))
    return items


def caption_items(voices: list[tuple], hook: str, style: dict, size: tuple[int, int], total: int, hook_words: list[dict] | None = None) -> list[dict]:
    """The label, the hook and the captions as separate text items. Every word of a group has its own item, in which that
    word is highlighted. voices: (start, seconds, text) of each spoken line, and if wanted also its caption_y and caption_mode.
    hook_words: [{text, weight}] for a line with the mode kinetic_hook; they replace the hook text at the top."""
    (w, h), font, first = size, "Montserrat ExtraBold", timeline.first_frame
    em = lambda lines: lines / timeline.line_ratio(font)  # noqa: E731  (style.yaml gives line heights)
    left, right = int(0.06 * w), int(style["safe_right"] * w)
    x, width = (left + w - right) / 2, w - left - right
    look = timeline.style(font, em(style["size"]), style["colour"], outline=style["outline"])
    items = [timeline.text("label", "label", 0, total, _esc(style["label"]),
                           timeline.style(font, em(30), opacity=1 - 0x20 / 255, align="left",
                                          background={"color": "#000000", "opacity": 1 - 0x80 / 255, "padding": 8}),
                           40, 70, anchor="top-left", layer=2)] if style["label"] else []
    if hook.strip() and not hook_words:
        items.append(timeline.text("hook", "hook", 0, first(style["hook_seconds"]), _esc(hook),
                                   timeline.style(font, em(style["hook_size"]), style["colour"], outline=style["outline"] * 1.2),
                                   x, int(0.13 * h), width=width, anchor="top", layer=1))
    for n, (start, seconds, text, *rest) in enumerate(voices, 1):
        y = int((rest[0] if rest and rest[0] else 0.5) * h)
        if mode := rest[1] if len(rest) > 1 else "":
            if mode != "none":
                items += _hook_and_words(n, start, seconds, text, y, mode, hook_words, style, size)
            continue
        for g, group in enumerate(chunks(word_times(text, start, seconds), style["max_words_on_screen"]), 1):
            words = [_esc(word) for *_, word in group]
            for i, (a, b, _) in enumerate(group):
                begin, end = first(a), first(group[i + 1][0] if i + 1 < len(group) else b)
                if end > begin:
                    items.append(timeline.text(f"cap-{n}-{g}-{i + 1}", "captions", begin, end, " ".join(words), look, x, y, width=width,
                                               group=f"cap-{n}-{g}",
                                               spans=[{"text": q, **({"color": style["highlight"]} if j == i else {})}
                                                      for j, q in enumerate(words)]))
    return items


def subtitles(voices: list[tuple], hook: str, style: dict, size: tuple[int, int], total: float) -> str:
    """The label, hook and captions as a subtitle file."""
    return render.ass(caption_items(voices, hook, style, size, frames(total)), size, 1)


def end_items(card: dict, start: int, length: int, size: tuple[int, int]) -> list[dict]:
    """Shop name, line, question and the small 'only the strap' line, inside the TikTok safe zone, on a plain background.
    card["clip"]: a moving background instead (endcard.py), with words that are typed."""
    if card.get("clip"):
        from . import endcard
        return [timeline.shot("end", "clip", start, length, file=card["clip"]), *endcard.texts(card, start, length)]
    w = size[0]
    x = (0.06 * w + 0.85 * w) / 2  # keep clear of TikTok's buttons on the right
    rows = [("shop", 128, "#f4e6d4", 640), ("line", 58, "#ffffff", 820), ("question", 54, "#ffc94d", 930), ("small", 34, "#b8a998", 1110)]
    return [timeline.shot("end", "color", start, length, color="#17110d"),
            *(timeline.text(f"end-{key}", "end", start, start + length, card[key], timeline.style("Montserrat ExtraBold", px, colour),
                            x, y, width=0.76 * w, attached="end") for key, px, colour, y in rows)]


def loudness(sound: Path) -> float:
    """The average level of a sound file in dB, so that a loud and a quiet file end up equally quiet in the mix."""
    found = re.search(r"mean_volume: (-?[\d.]+) dB", _run(["-t", "60", "-i", str(sound), "-vn", "-af", "volumedetect", "-f", "null", "-"]))
    if not found:
        raise ValueError(f"The sound file {sound.name} cannot be read. Remove it or use an MP3.")
    return float(found[1])


# ---- the whole video ----
def compose(segments: list[Segment], voices: list[Voice], base: Path, *, hook: str, captions: dict, card: dict, audio: dict,
            ambience: Path | None = None, music: dict | None = None, hook_words: list[dict] | None = None,
            effects: list[dict] | None = None, texts: list[dict] | None = None) -> dict:
    """The timeline of a video. File names are written relative to base where possible. ambience: a sound file of a room, looped
    very quietly under the whole video and lowered while someone speaks. hook_words: see caption_items. effects: short sounds,
    each {file, start, seconds, db, loop} with start and length in seconds. texts: finished text items (timeline.text) on top."""
    def name(path: Path) -> str:
        path = Path(path).resolve()
        return path.relative_to(base.resolve()).as_posix() if path.is_relative_to(base.resolve()) else path.as_posix()

    size, shots, room, t = (1080, 1920), [], [], 0
    for i, seg in enumerate(segments, 1):
        n, clip_ = frames(seg.seconds), seg.kind == "clip" and seg.file.suffix.lower() == ".mp4"
        keys = [] if clip_ else timeline.ken_burns(seg.zoom, n, SLOW_ZOOM if seg.slow else ZOOM, PAN_ZOOM)
        shots.append(timeline.shot(f"shot-{i}", "clip" if clip_ else "still", t, n, file=name(seg.file),
                                   clip_in=round(seg.clip_in * FPS, 4) if clip_ else 0, keyframes=keys))
        if clip_ and not seg.mute and media.probe(seg.file)[1]:
            room.append(timeline.sound(f"room-{i}", "ambient", t, name(seg.file), clip_in=round(seg.clip_in * FPS, 4),
                                       frames=round(seg.seconds * FPS, 4), volume=audio["ambient_db"], fade_out=6, linked=f"shot-{i}"))
        t += n
    fade, last = card.get("dissolve_frames", 3), frames(card["seconds"])
    total = t + last - fade
    spoken = [(v.start, tts.seconds(v.file), v.text, v.caption_y, v.caption_mode) for v in voices]
    lines = [timeline.sound(f"voice-{i}", "voice", round(v.start * FPS, 4), name(v.file), words=v.text) for i, v in enumerate(voices, 1)]
    talk = [{**v, "frames": tts.seconds(line.file) * FPS} for v, line in zip(lines, voices)] if ambience or music else []
    if ambience:
        room.append(timeline.sound("ambience", "ambient", 0, name(ambience), frames=total, loop=True, fade_in=15,
                                   volume=round(min(audio["ambience_db"] - loudness(ambience), 20), 1),
                                   keyframes=timeline.duck(talk, 0, total, db=audio["ambience_duck_db"])))
    for i, e in enumerate(effects or [], 1):
        room.append(timeline.sound(f"sfx-{i}", "sfx", round(e["start"] * FPS, 4), name(e["file"]), frames=round(e["seconds"] * FPS, 4),
                                   volume=round(min(e["db"] - loudness(e["file"]), 20), 1), fade_in=1, fade_out=6, loop=bool(e.get("loop"))))
    if music:
        from . import music as library
        room += library.items(music, talk, total, t - fade)
    return timeline.new(*size, total, [*shots, *end_items(card, t - fade, last, size), *caption_items(spoken, hook, captions, size, total, hook_words),
                                       *(texts or []), *lines, *room],
                        [{"from": shots[-1]["id"], "to": "end", "type": "dissolve", "frames": fade}] if fade else [],
                        {"lufs": audio["lufs"], "fade_out": {"start": t, "frames": last - fade}})


def build(segments: list[Segment], voices: list[Voice], out: Path, *, hook: str, captions: dict, card: dict, audio: dict,
          preview: bool = False, ambience: Path | None = None, music: dict | None = None, hook_words: list[dict] | None = None,
          effects: list[dict] | None = None, texts: list[dict] | None = None) -> dict:
    """Edit the final video. Returns {"seconds": total, "body": length without the end card, "starts", "timeline"}."""
    tl = compose(segments, voices, out.parent, hook=hook, captions=captions, card=card, audio=audio, ambience=ambience, music=music,
                 hook_words=hook_words, effects=effects, texts=texts)
    render.render(tl, out.parent, out, preview=preview)
    shots = timeline.shots_of(tl)[:-1]
    return {"seconds": round(tl["canvas"]["frames"] / FPS, 2), "body": round(timeline.end_of(shots[-1]) / FPS, 2),
            "starts": [round(s["start"] / FPS, 2) for s in shots], "timeline": tl}


from . import render  # noqa: E402  (render uses the helpers above)
