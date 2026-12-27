"""Makes the video file from a timeline (timeline.py), on this computer with ffmpeg, for free. No AI is called here."""
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import editor, media, timeline
from .timeline import FPS

XFADE = {"dissolve": "fade", "fade": "fadeblack"}


def _int(x: float) -> int:
    return int(x + 1e-6)


def _sec(frames: float) -> float:
    return round(frames / FPS, 6)


# ---- shots ----
def _steps(keys: list[dict], field: str) -> str:
    """An ffmpeg expression for a value that moves evenly from keyframe to keyframe."""
    if all(k[field] == keys[0][field] for k in keys):
        return f"{keys[0][field]:g}"
    out = f"{keys[-1][field]:g}"
    for a, b in reversed(list(zip(keys, keys[1:]))):
        d = round(b[field] - a[field], 6)
        on = f"(on-{a['frame']})" if a["frame"] else "on"
        part = f"{a[field]:g}{'-' if d < 0 else '+'}{abs(d):g}*{on}/{b['frame'] - a['frame']}"
        out = part if b is keys[-1] else f"if(lt(on,{b['frame']}),{part},{out})"
    return out


def _still(src: Path, out: Path, frames: int, keys: list[dict], size: tuple[int, int], preview: bool) -> None:
    """A smooth zoom or pan. Rendered at twice the size first, then scaled down, so it does not jitter."""
    (w, h), k = size, 1 if preview else 2
    W, H = w * k, h * k
    keys = keys or [{"frame": 0, "zoom": 1, "x": .5, "y": .5}]
    xy = [f"{n}='i{d}/2-(i{d}/zoom/2)'" if all(q[n] == .5 for q in keys) else f"{n}='(i{d}-i{d}/zoom)*({_steps(keys, n)})'"
          for n, d in (("x", "w"), ("y", "h"))]
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},"
          f"zoompan=z='{_steps(keys, 'zoom')}':{':'.join(xy)}:d=1:s={W}x{H}:fps={FPS},scale={w}:{h}:flags=lanczos,setsar=1,format=yuv420p")
    _encode(["-loop", "1", "-framerate", str(FPS), "-i", str(src)], vf, frames, out, preview)


def _encode(source: list[str], vf: str, frames: int, out: Path, preview: bool) -> None:
    editor._run([*source, "-vf", vf, "-frames:v", str(frames), "-an", *editor.ENCODE, "-preset",
                 "ultrafast" if preview else "veryfast", "-crf", "18", str(out)])


def _picture(item: dict, texts: list[dict], base: Path, out: Path, size: tuple[int, int], k: float) -> None:
    """A shot that stands still: a colour or picture with the texts that belong to it, such as the end card."""
    if item["kind"] == "color":
        im = Image.new("RGB", size, item["color"])
    else:
        with Image.open(base / item["file"]) as src:
            r = max(size[0] / src.width, size[1] / src.height)
            im = src.convert("RGB").resize((round(src.width * r), round(src.height * r)), Image.LANCZOS)
        x, y = (im.width - size[0]) // 2, (im.height - size[1]) // 2
        im = im.crop((x, y, x + size[0], y + size[1]))
    draw = ImageDraw.Draw(im)
    for t in texts:
        s = t["style"]
        font = ImageFont.truetype(str(timeline.font_path(s["font"])), max(10, _int(s["size"] * k)))
        words = media._wrap(draw, t["text"], font, _int(t["width"] * k)) if t["width"] else t["text"]
        draw.multiline_text((t["x"] * k, t["y"] * k), words, font=font, fill=s["color"], align=s["align"], spacing=_int(s["spacing"] * k),
                            anchor={"middle": "mm", "top": "ma", "top-left": "la"}[t["anchor"]],
                            stroke_width=round(s["outline"]["width"] * k), stroke_fill=s["outline"]["color"])
    im.save(out)


def _drawn(tl: dict) -> dict[str, list[dict]]:
    """Texts that belong to a still shot and do not move are drawn on it. All other texts are laid over the video."""
    calm = {i["id"] for i in tl["items"] if i["track"] == "video" and i["kind"] != "clip" and not i["keyframes"]}
    out: dict[str, list[dict]] = {}
    whole = {i["id"]: (i["start"], i["frames"]) for i in tl["items"] if i["id"] in calm}
    for t in tl["items"]:
        if t["kind"] == "text" and t["attached"] in calm and t["animation"]["preset"] == "none" and not t["spans"] \
                and not t["style"].get("background") and not t["style"].get("shadow") and (t["start"], t["frames"]) == whole[t["attached"]]:
            out.setdefault(t["attached"], []).append(t)
    return out


# ---- texts (ASS subtitles, drawn by libass inside ffmpeg) ----
HEAD = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\nPlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
ALIGN = {"middle": 5, "top": 8, "top-left": 7}


def _t(frame: int) -> str:
    return editor._t(timeline.centiseconds(frame) / 100)


def ass(items: list[dict], size: tuple[int, int], k: float) -> str:
    """The texts as a subtitle file. k: output size / canvas size."""
    (w, h), styles, events, colour = size, {}, [], editor._ass_colour
    for t in items:
        s = t["style"]
        box, shadow = s.get("background"), s.get("shadow")
        x, y = t["x"] * k, t["y"] * k
        if t["anchor"] == "top-left":
            left, right = _int(x), max(0, w - _int(x + t["width"] * k)) if t["width"] else 0
        elif t["width"]:
            left, right = max(0, _int(x - t["width"] * k / 2)), max(0, _int(w - x - t["width"] * k / 2))
        else:
            left = right = 0
        ink = colour(s["color"], round((1 - s["opacity"]) * 255))
        edge = colour(box["color"], round((1 - box["opacity"]) * 255)) if box else colour(s["outline"]["color"])
        behind = colour(shadow["color"], round((1 - shadow["opacity"]) * 255)) if shadow else edge if box else "&H64000000"
        line = (max(1, _int(box["padding"] * k)) if box else max(1, round(s["outline"]["width"] * k)) if s["outline"]["width"] else 0)
        look = (f"{s['font']},{_int(s['size'] * timeline.line_ratio(s['font']) * k)},{ink},{colour(s['color'])},{edge},{behind},0,"
                f"{-1 if s['italic'] else 0},0,0,100,100,0,0,{3 if box else 1},{line},{round(shadow['y'] * k) if shadow else 0},"
                f"{ALIGN[t['anchor']]},{left},{right},{_int(y) if t['anchor'] != 'middle' else 0},1")
        name = styles.setdefault(look, f"T{len(styles)}")
        words = " ".join(f"{{\\c{colour(p['color'])}&}}{editor._esc(p['text'])}{{\\c{colour(s['color'])}&}}" if p.get("color")
                         else editor._esc(p["text"]) for p in t["spans"]) or "\\N".join(map(editor._esc, t["text"].split("\n")))
        effect, words = _animate(t, words, _int(x), _int(y), k)
        if effect == f"{{\\pos({_int(x)},{_int(y)})}}" and t["width"] and (t["anchor"] == "top" or t["anchor"] == "middle" and _int(y) * 2 == h):
            effect = ""  # the margins already put it there, and then two texts at the same time move apart by themselves
        events.append(f"Dialogue: {t['layer']},{_t(t['start'])},{_t(t['start'] + t['frames'])},{name},,0,0,0,,{effect}{words}")
    return (HEAD.format(w=w, h=h) + "".join(f"Style: {name},{look}\n" for look, name in styles.items())
            + "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" + "\n".join(events) + "\n")


def _animate(t: dict, words: str, x: int, y: int, k: float) -> tuple[str, str]:
    a, pos = t["animation"], f"\\pos({x},{y})"
    ms = round(min(a.get("frames", 6), t["frames"]) * 1000 / FPS)
    tags = {"none": pos, "fade": f"{pos}\\fad({ms},{ms if a.get('out') else 0})"}
    for preset in ("pop", "stacked-hook"):
        tags[preset] = f"{pos}\\fscx{a.get('from', 70)}\\fscy{a.get('from', 70)}\\t(0,{ms},\\fscx100\\fscy100)\\fad({ms // 2},0)"
    dx, dy = {"up": (0, 1), "down": (0, -1), "left": (1, 0), "right": (-1, 0)}[a.get("direction", "up")]
    d = round(a.get("distance", 80) * k)
    tags["slide"] = f"\\move({x + dx * d},{y + dy * d},{x},{y},0,{ms})\\fad({ms},0)"
    if a["preset"] == "typewriter":  # every letter has its own start time
        step = a.get("per_letter", 2) * 1000 / FPS
        words = "".join(f"{{\\alpha&HFF&\\t({round(i * step)},{round(i * step) + 1},\\alpha&H00&)}}{c}"
                        for i, c in enumerate(editor._esc(t["text"])))
    return f"{{{tags.get(a['preset'], pos)}{_blur(t, k)}}}", words


def _blur(t: dict, k: float) -> str:
    return f"\\blur{t['style']['shadow']['blur'] * k / 3:.1f}" if t["style"].get("shadow") else ""


# ---- sound ----
def _volume(keys: list[dict]) -> str:
    out = f"{keys[-1]['db']:g}"
    for a, b in reversed(list(zip(keys, keys[1:]))):
        t0, t1 = _sec(a["frame"]), _sec(b["frame"])
        out = f"if(lt(t,{t1:g}),{a['db']:g}+({b['db'] - a['db']:g})*(t-{t0:g})/{max(t1 - t0, 1e-3):g},{out})"
    return f"volume='pow(10,({out})/20)':eval=frame"


def _sound(i: dict, base: Path, n: int, total: float) -> tuple[list[str], str]:
    long = i["frames"] if i["frames"] is not None else total - i["start"] if i["loop"] else None
    args = [*(["-stream_loop", "-1"] if i["loop"] else []), *(["-ss", f"{_sec(i['in']):.2f}"] if i["in"] or i["track"] == "ambient" else []),
            *(["-t", f"{_sec(long):.2f}"] if long is not None else []), "-i", str((base / i["file"]).resolve())]
    f = [f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo"]
    if i["volume"]:
        f.append(f"volume={i['volume']:g}dB")
    if i["keyframes"]:
        f.append(_volume(i["keyframes"]))
    if i["fade_in"]:
        f.append(f"afade=t=in:st=0:d={_sec(i['fade_in']):g}")
    if i["fade_out"] and long is not None:
        f.append(f"afade=t=out:st={max(_sec(long) - _sec(i['fade_out']), 0):.2f}:d={_sec(i['fade_out']):g}")
    ms = int(round(i["start"] / FPS * 1000, 3))
    return args, ",".join([*f, f"adelay={ms}|{ms}"]) + f"[a{n}]"


# ---- the whole video ----
def _runs(tl: dict) -> tuple[list[list[dict]], list[dict]]:
    """Shots joined by plain cuts form a run; runs are joined by transitions. A gap between shots is black."""
    joins = {(t["from"], t["to"]): t for t in tl["transitions"]}
    runs, links, at = [[]], [], 0
    shots = timeline.shots_of(tl)
    for a, b in zip([None, *shots], shots):
        if a and (t := joins.get((a["id"], b["id"]))):
            links.append(t)
            runs.append([])
        elif b["start"] > at:
            runs[-1].append(timeline.shot(f"gap{at}", "color", at, b["start"] - at, color="#000000"))
        runs[-1].append(b)
        at = b["start"] + b["frames"]
    if at < tl["canvas"]["frames"]:
        runs[-1].append(timeline.shot(f"gap{at}", "color", at, tl["canvas"]["frames"] - at, color="#000000"))
    return runs, links


def render(tl: dict, base: Path, out: Path, *, preview: bool = False, music: bool = True) -> None:
    """Make out (mp4) from the timeline. base: the folder the file names in the timeline start from. music False: leave the
    music out. A preview has half the size."""
    canvas = tl["canvas"]
    k = .5 if preview else 1
    size = (round(canvas["width"] * k), round(canvas["height"] * k))
    total = _sec(canvas["frames"])
    drawn, (runs, links) = _drawn(tl), _runs(tl)
    work = Path(tempfile.mkdtemp(prefix="edit-", dir=out.parent))
    try:
        inputs, graph = [], []
        for r, run in enumerate(runs):
            if len(run) == 1 and run[0]["kind"] != "clip" and not run[0]["keyframes"]:
                _picture(run[0], drawn.get(run[0]["id"], []), base, work / f"still{r}.png", size, k)
                inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{_sec(run[0]['frames']):.2f}", "-i", f"still{r}.png"]
            else:
                names = []
                for n, i in enumerate(run):
                    path = work / f"run{r}-{n:02d}.mp4"
                    if i["kind"] == "clip":
                        editor.clip(base / i["file"], path, _sec(i["frames"]), _sec(i["in"]), size, preview)
                    elif i["keyframes"]:
                        _still(base / i["file"], path, i["frames"], i["keyframes"], size, preview)
                    else:
                        _picture(i, drawn.get(i["id"], []), base, work / "still.png", size, k)
                        _encode(["-loop", "1", "-framerate", str(FPS), "-i", str(work / "still.png")], "setsar=1,format=yuv420p",
                                i["frames"], path, preview)
                    names.append(f"file '{path.name}'\n")
                (work / f"run{r}.txt").write_text("".join(names), encoding="utf-8")
                editor._run(["-f", "concat", "-safe", "0", "-i", f"run{r}.txt", "-c", "copy", f"run{r}.mp4"], cwd=work)
                inputs += ["-i", f"run{r}.mp4"]
            graph.append(f"[{r}:v]fps={FPS},setsar=1,format=yuv420p[r{r}]")
        last = "r0"
        for r, t in enumerate(links, 1):
            kind = XFADE.get(t["type"]) or "slide" + t.get("direction", "left")
            graph.append(f"[{last}][r{r}]xfade=transition={kind}:duration={_sec(t['frames']):.3f}:offset={_sec(runs[r][0]['start']):.3f}[x{r}]")
            last = f"x{r}"

        texts = [i for i in tl["items"] if i["kind"] == "text" and i not in drawn.get(i["attached"], [])]
        (work / "subs.ass").write_text(ass(texts, size, k), encoding="utf-8")
        (work / "fonts").mkdir()
        for name in {timeline.font_path(i["style"]["font"]) for i in texts}:
            shutil.copy(name, work / "fonts")
        shades = [f"drawbox=x=0:y=0:w=iw:h=ih:t=fill:color={i['color'].replace('#', '0x')}@{i['opacity']:g}:"
                  f"enable='between(n,{i['start']},{i['start'] + i['frames'] - 1})'" for i in tl["items"] if i["track"] == "overlay"]
        graph.append(f"[{last}]{','.join([*shades, 'ass=subs.ass:fontsdir=fonts'])}[v]")

        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={total:.3f}[base]")
        mix, songs, n = ["[base]"], [], len(runs)
        for i in tl["items"]:
            if i["kind"] == "audio" and (music or i["track"] != "music"):
                args, chain = _sound(i, base, n, canvas["frames"])
                inputs += args
                graph.append(chain)
                (songs if i["track"] == "music" else mix).append(f"[a{n}]")
                n += 1
        end = [f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first"]
        if fade := tl["master"].get("fade_out"):
            end.append(f"afade=t=out:st={_sec(fade['start']):.2f}:d={_sec(fade['frames']):.2f}")
        if tl["master"].get("lufs") is not None:
            end.append(f"loudnorm=I={tl['master']['lufs']}:TP=-1.5:LRA=11,aresample=48000")
        if songs:  # the music joins after the voice has its final level: it keeps its own volume and its own fade at the end
            graph.append(",".join(end) + "[talk]")
            end = [f"[talk]{''.join(songs)}amix=inputs={len(songs) + 1}:normalize=0:duration=first",
                   "aresample=192000,alimiter=limit=0.84:level=false,aresample=48000"]
        graph.append(",".join(end) + "[a]")
        editor._run([*inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
                     "-c:v", "libx264", "-preset", "ultrafast" if preview else "veryfast", "-crf", "28" if preview else "20",
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out.resolve())], cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
