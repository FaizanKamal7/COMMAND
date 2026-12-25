"""Multi-scene editing on this computer, free: Ken Burns stills, trimmed clips, word-by-word captions, hook text,
a small label, the end card, voice and room sound mixed to about -14 LUFS. Renders 1080x1920 (540x960 for previews).

The single_take style keeps using media.cut(); nothing here changes it."""
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from . import media, tts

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


def still(src: Path, out: Path, seconds: float, zoom: str, size: tuple[int, int], slow: bool = False, preview: bool = False) -> None:
    """A slow, smooth zoom or pan. Rendered at twice the size first, then scaled down, so it does not jitter."""
    w, h = size
    k = 1 if preview else 2
    W, H, n = w * k, h * k, frames(seconds)
    a = SLOW_ZOOM if slow else ZOOM
    center = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    z, xy = {"in": (f"1+{a}*on/{n}", center), "out": (f"{1 + a}-{a}*on/{n}", center),
             "pan_left": (str(PAN_ZOOM), f"x='(iw-iw/zoom)*(1-on/{n})':y='ih/2-(ih/zoom/2)'"),
             "pan_right": (str(PAN_ZOOM), f"x='(iw-iw/zoom)*on/{n}':y='ih/2-(ih/zoom/2)'")}.get(zoom, (f"1+{a}*on/{n}", center))
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},"
          f"zoompan=z='{z}':{xy}:d=1:s={W}x{H}:fps={FPS},scale={w}:{h}:flags=lanczos,setsar=1,format=yuv420p")
    _run(["-loop", "1", "-framerate", str(FPS), "-i", str(src), "-vf", vf, "-frames:v", str(n), "-an", *ENCODE,
          "-preset", "ultrafast" if preview else "veryfast", "-crf", "18", str(out)])


def clip(src: Path, out: Path, seconds: float, clip_in: float, size: tuple[int, int], preview: bool = False) -> None:
    """The chosen part of a clip, scaled up with lanczos. A clip that is too short holds its last frame."""
    w, h = size
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},fps={FPS},setsar=1,"
          f"tpad=stop_mode=clone:stop_duration={seconds:.2f},format=yuv420p")
    _run(["-ss", f"{clip_in:.2f}", "-i", str(src), "-vf", vf, "-frames:v", str(frames(seconds)), "-an", *ENCODE,
          "-preset", "ultrafast" if preview else "veryfast", "-crf", "18", str(out)])


def end_card(card: dict, out: Path, size: tuple[int, int]) -> None:
    """Shop name, line, question and the small 'only the strap' line, inside the TikTok safe zone."""
    w, h = size
    k = h / 1920
    im = Image.new("RGB", size, "#17110d")
    draw = ImageDraw.Draw(im)
    font = lambda px: ImageFont.truetype(str(FONTS / "Montserrat-ExtraBold.ttf"), max(10, int(px * k)))  # noqa: E731
    cx = (0.06 * w + 0.85 * w) / 2  # keep clear of TikTok's buttons on the right
    rows = [(card["shop"], 128, "#f4e6d4", 640), (card["line"], 58, "#ffffff", 820),
            (card["question"], 54, "#ffc94d", 930), (card["small"], 34, "#b8a998", 1110)]
    for text, px, colour, y in rows:
        f = font(px)
        draw.multiline_text((cx, y * k), media._wrap(draw, text, f, int(0.76 * w)), font=f, fill=colour, anchor="mm",
                            align="center", spacing=int(10 * k))
    im.save(out)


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


def subtitles(voices: list[tuple], hook: str, style: dict, size: tuple[int, int], total: float) -> str:
    """voices: (start, seconds, text) or (start, seconds, text, caption_y) of each spoken line."""
    w, h = size
    k = h / 1920
    font = "Montserrat ExtraBold"
    white, hi, black = _ass_colour(style["colour"]), _ass_colour(style["highlight"]), _ass_colour("#000000")
    ml, mr = int(0.06 * w), int(style["safe_right"] * w)
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
            "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,{font},{int(style['size'] * k)},{white},{white},{black},&H64000000,0,0,0,0,100,100,0,0,1,"
            f"{max(1, round(style['outline'] * k))},0,5,{ml},{mr},0,1\n"
            f"Style: Hook,{font},{int(style['hook_size'] * k)},{white},{white},{black},&H64000000,0,0,0,0,100,100,0,0,1,"
            f"{max(1, round(style['outline'] * k * 1.2))},0,8,{ml},{mr},{int(0.13 * h)},1\n"
            f"Style: Label,{font},{int(30 * k)},{_ass_colour('#ffffff', 0x20)},{white},&H80000000,&H80000000,0,0,0,0,100,100,0,0,3,"
            f"{max(1, int(8 * k))},0,7,{int(40 * k)},0,{int(70 * k)},1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    events = [f"Dialogue: 2,{_t(0)},{_t(total)},Label,,0,0,0,,{_esc(style['label'])}"]
    if hook.strip():
        events.append(f"Dialogue: 1,{_t(0)},{_t(style['hook_seconds'])},Hook,,0,0,0,,{_esc(hook)}")
    for start, seconds, text, *rest in voices:
        y = rest[0] if rest and rest[0] else None
        pos = f"{{\\pos({(ml + w - mr) // 2},{int(y * h)})}}" if y else ""
        for group in chunks(word_times(text, start, seconds), style["max_words_on_screen"]):
            for i, (a, b, _) in enumerate(group):
                end = group[i + 1][0] if i + 1 < len(group) else b
                shown = " ".join((f"{{\\c{hi}&}}{_esc(x)}{{\\c{white}&}}" if j == i else _esc(x)) for j, (_, _, x) in enumerate(group))
                events.append(f"Dialogue: 0,{_t(a)},{_t(end)},Cap,,0,0,0,,{pos}{shown}")
    return head + "\n".join(events) + "\n"


# ---- the whole video ----
def build(segments: list[Segment], voices: list[Voice], out: Path, *, hook: str, captions: dict, card: dict, audio: dict,
          preview: bool = False) -> dict:
    """Edit the final video. Returns {"seconds": total, "body": length without the end card}."""
    size = (540, 960) if preview else (1080, 1920)
    work = Path(tempfile.mkdtemp(prefix="edit-", dir=out.parent))
    try:
        parts, starts, t = [], [], 0.0
        for i, seg in enumerate(segments):
            path = work / f"seg{i:02d}.mp4"
            if seg.kind == "clip" and seg.file.suffix.lower() == ".mp4":
                clip(seg.file, path, seg.seconds, seg.clip_in, size, preview)
            else:
                still(seg.file, path, seg.seconds, seg.zoom, size, seg.slow, preview)
            parts.append(path)
            starts.append(t)
            t += frames(seg.seconds) / FPS
        body = t
        (work / "list.txt").write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
        _run(["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "body.mp4"], cwd=work)

        fade = card.get("dissolve_frames", 3) / FPS
        end_seconds = card["seconds"]
        total = body + end_seconds - fade
        end_card(card, work / "end.png", size)
        spoken = [(v.start, tts.seconds(v.file), v.text, v.caption_y) for v in voices]
        (work / "subs.ass").write_text(subtitles(spoken, hook, captions, size, total), encoding="utf-8")
        (work / "fonts").mkdir()
        shutil.copy(FONTS / captions.get("font", "Montserrat-ExtraBold.ttf"), work / "fonts")

        inputs = ["-i", "body.mp4", "-loop", "1", "-framerate", str(FPS), "-t", f"{end_seconds:.2f}", "-i", "end.png"]
        graph = [f"[0:v]fps={FPS},setsar=1,format=yuv420p[b]", f"[1:v]fps={FPS},setsar=1,format=yuv420p[e]",
                 f"[b][e]xfade=transition=fade:duration={fade:.3f}:offset={body - fade:.3f}[x]",
                 "[x]ass=subs.ass:fontsdir=fonts[v]",
                 f"anullsrc=r=48000:cl=stereo,atrim=duration={total:.3f}[base]"]
        mix, n = ["[base]"], 2
        for v in voices:
            inputs += ["-i", str(v.file)]
            ms = int(v.start * 1000)
            graph.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[v{n}]")
            mix.append(f"[v{n}]")
            n += 1
        for seg, start in zip(segments, starts):
            if seg.kind != "clip" or seg.mute or seg.file.suffix.lower() != ".mp4" or not media.probe(seg.file)[1]:
                continue
            inputs += ["-ss", f"{seg.clip_in:.2f}", "-t", f"{seg.seconds:.2f}", "-i", str(seg.file)]
            ms = int(start * 1000)
            graph.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={audio['ambient_db']}dB,"
                         f"afade=t=out:st={max(seg.seconds - 0.2, 0):.2f}:d=0.2,adelay={ms}|{ms}[a{n}]")
            mix.append(f"[a{n}]")
            n += 1
        graph.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,"
                     f"afade=t=out:st={body:.2f}:d={end_seconds - fade:.2f},"
                     f"loudnorm=I={audio['lufs']}:TP=-1.5:LRA=11,aresample=48000[a]")
        _run([*inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
              "-c:v", "libx264", "-preset", "ultrafast" if preview else "veryfast", "-crf", "28" if preview else "20",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out.resolve())], cwd=work)
        return {"seconds": round(total, 2), "body": round(body, 2), "starts": [round(s, 2) for s in starts]}
    finally:
        shutil.rmtree(work, ignore_errors=True)
