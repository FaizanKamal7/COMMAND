"""The moving end card: your real product photo with a slow zoom, the shop name and the address typed letter by letter, and
snow if you want it. The picture is made here with ffmpeg, free; the words are normal texts of the timeline, so they can be
edited in the browser editor. Only used if a style asks for it (editor.compose, card["clip"])."""
import random
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import editor, timeline

SIZE = (1080, 1920)
X = (0.06 + 0.85) / 2 * SIZE[0]  # keep clear of TikTok's buttons on the right
WIDE = 0.76 * SIZE[0]
SHOP, LINE, SMALL = 128, 58, 34  # letter sizes
PILL = (620, 104)
FONT = "Montserrat ExtraBold"


def layout(card: dict) -> dict:
    """Where everything stands: the slogan's lines, and the middle of each row."""
    lines = timeline.wrap(card["line"], FONT, LINE, WIDE) if card.get("line") else ""
    y = {"shop": 1000}
    bottom = 1090 + 74 * len(lines.split("\n")) if lines else 1090
    y["line"] = (1090 + bottom) / 2
    if card.get("question"):
        y["question"] = bottom + 24 + PILL[1] / 2
        bottom = y["question"] + PILL[1] / 2
    y["small"] = bottom + 60
    return {"lines": lines, "y": y}


def texts(card: dict, start: int, length: int) -> list[dict]:
    """The words of the end card. start, length: frames."""
    at, end, make = layout(card), start + length, timeline.text
    shade = {"x": 0, "y": 3, "blur": 10, "color": "#000000", "opacity": .7}
    look = lambda px, colour, **k: timeline.style(FONT, px, colour, outline=2 if k else 0, **k)  # noqa: E731
    first, typing = start + 5, len(card["shop"]) * 2
    then = first + typing + 2
    out = [make("end-shop", "end", first, end, card["shop"], look(SHOP, "#F4E6D4", shadow=shade), X, at["y"]["shop"],
                animation={"preset": "typewriter", "per_letter": 2})]
    if at["lines"]:
        out.append(make("end-line", "end", then, end, at["lines"], look(LINE, "#FFFFFF", shadow=shade), X, at["y"]["line"],
                        animation={"preset": "fade", "frames": 6}))
    if card.get("question"):
        out.append(make("end-question", "end", then + 6, end, card["question"], look(48, "#1C1410"), X + 34, at["y"]["question"],
                        animation={"preset": "typewriter", "per_letter": 2}))
    if card.get("small"):
        out.append(make("end-small", "end", then, end, card["small"], look(SMALL, "#E6D9CB", shadow=shade), X, at["y"]["small"],
                        animation={"preset": "fade", "frames": 6}))
    return out


def _front(card: dict) -> Image.Image:
    """What lies over the photo: a dark lower half, so the words can be read, and the search bar."""
    w, h = SIZE
    dark = Image.new("L", (1, h))
    dark.putdata([round(255 * (.25 + .6 * min(max((y - 620) / 380, 0), 1))) for y in range(h)])
    im = Image.new("RGBA", SIZE, "#17110D")
    im.putalpha(dark.resize(SIZE))
    if card.get("question"):
        k, y = 3, layout(card)["y"]["question"]  # drawn three times as large, for smooth edges
        bar = Image.new("RGBA", (PILL[0] * k, PILL[1] * k), (0, 0, 0, 0))
        draw, r = ImageDraw.Draw(bar), PILL[1] * k / 2
        draw.rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), r, fill="#FFFFFF")
        cx, cy, s = 62 * k, bar.height / 2 - 4 * k, 17 * k
        draw.ellipse((cx - s, cy - s, cx + s, cy + s), outline="#8A7C70", width=6 * k)
        draw.line((cx + s * .72, cy + s * .72, cx + s * 1.6, cy + s * 1.6), fill="#8A7C70", width=7 * k)
        im.alpha_composite(bar.resize(PILL, Image.LANCZOS), (round(X - PILL[0] / 2), round(y - PILL[1] / 2)))
    return im


def _snow(size: int, count: int, seed: int) -> Image.Image:
    """Flakes on a picture that is two screens high and repeats after one."""
    w, h = SIZE
    im, dice = Image.new("RGBA", (w, 2 * h), (255, 255, 255, 0)), random.Random(seed)
    draw = ImageDraw.Draw(im)
    for _ in range(count):
        x, y, r, a = dice.uniform(0, w), dice.uniform(0, h), dice.uniform(.5, 1) * size, dice.randint(120, 220)
        for up in (0, h):
            draw.ellipse((x - r, y + up - r, x + r, y + up + r), fill=(255, 255, 255, a))
    return im


def line_with_hearts(draw: ImageDraw.ImageDraw, line: str, font: ImageFont.FreeTypeFont, px: int, y: float, middle: float = X, colour: str = "#F4E6D4") -> None:
    """One centred line. Hearts are drawn, because the fonts have none."""
    heart = px * .8
    parts = re.split("[♥❤♡]\ufe0f?", line)
    x = middle - (sum(font.getlength(p) for p in parts) + heart * (len(parts) - 1)) / 2
    for i, part in enumerate(parts):
        if i:
            r, cx = heart * .22, x + heart / 2
            for side in (-1, 1):
                draw.ellipse((cx + side * r - r, y - 1.6 * r, cx + side * r + r, y + .4 * r), fill=colour)
            draw.polygon([(cx - 1.85 * r, y - .1 * r), (cx + 1.85 * r, y - .1 * r), (cx, y + 1.9 * r)], fill=colour)
            draw.rectangle((cx - r, y - .7 * r, cx + r, y), fill=colour)
            x += heart
        draw.text((x, y), part, font=font, fill=colour, anchor="lm")
        x += font.getlength(part)


def written(photo: Path, lines: list[str], out: Path) -> None:
    """A real product photo, darker and out of focus, with the engraving written over it. For an engraving the AI cannot spell."""
    w, h = SIZE
    with Image.open(photo) as src:
        im = ImageOps.fit(src.convert("RGB"), SIZE, Image.LANCZOS).filter(ImageFilter.GaussianBlur(10))
    im = Image.blend(im, Image.new("RGB", SIZE, "#17110D"), .5)
    draw, face = ImageDraw.Draw(im), lambda px: ImageFont.truetype(str(timeline.font_path("Lora SemiBold")), px)
    long = max(face(100).getlength(x) for x in lines)
    px = min(96, int(100 * WIDE / long))
    for i, line in enumerate(lines):
        line_with_hearts(draw, line, face(px), px, .42 * h + (i - (len(lines) - 1) / 2) * px * 1.5)
    im.save(out, "JPEG", quality=92)


def background(photo: Path | None, card: dict, seconds: float, out: Path) -> None:
    """The picture of the end card as a clip. photo: a real photo of the product; without one the background is plain."""
    (w, h), n = SIZE, editor.frames(seconds)
    with tempfile.TemporaryDirectory(prefix="endcard-") as tmp:
        base = Path(tmp)
        if not photo:
            Image.new("RGB", SIZE, "#3A2A1E").save(base / "plain.png")
        _front(card).save(base / "front.png")
        still = ["-loop", "1", "-framerate", str(editor.FPS), "-i"]
        inputs = [*still, str(photo or base / "plain.png"), *still, str(base / "front.png")]
        graph = (f"[0:v]scale={2 * w}:{2 * h}:force_original_aspect_ratio=increase:flags=lanczos,crop={2 * w}:{2 * h},"
                 f"zoompan=z='1+{editor.SLOW_ZOOM}*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={2 * w}x{2 * h}:fps={editor.FPS},"
                 f"scale={w}:{h}:flags=lanczos,setsar=1[p];[p][1:v]overlay[v0]")
        if card.get("snow"):
            for i, (size, count, speed) in enumerate(((4, 90, 150), (8, 45, 260))):
                _snow(size, count, i).save(base / f"snow{i}.png")
                inputs += [*still, str(base / f"snow{i}.png")]
                graph += f";[v{i}][{i + 2}:v]overlay=x='12*sin(t*1.7+{i})':y='-H+mod({speed}*t,H)'[v{i + 1}]"
        last = "v2" if card.get("snow") else "v0"
        editor._run([*inputs, "-filter_complex", f"{graph};[{last}]format=yuv420p[v]", "-map", "[v]", "-frames:v", str(n), "-an", *editor.ENCODE,
                     "-preset", "veryfast", "-crf", "18", str(out)])
