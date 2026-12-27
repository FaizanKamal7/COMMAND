"""Images and videos: Google's models for the pictures, ffmpeg on this computer for the text on screen."""
import asyncio
import base64
import io
import re
import secrets
import subprocess
import tempfile
from pathlib import Path

import httpx
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import config, prices, providers

API = "https://generativelanguage.googleapis.com/v1beta"
SIZE = (720, 1280)
END_CARD = 2.0
INTRO = 2.0
FONT = Path(__file__).parent / "static" / "fonts" / "Lora-SemiBold.ttf"

# US dollars, checked 19 December 2026: https://aistudio.google.com/docs/pricing
IMAGE_PRICE = 0.0336
VIDEO_TOKENS = {"360p": 1931, "720p": 5792}  # per second
VIDEO_PRICE = 12 / 1_000_000  # per token


def video_price(seconds: int, resolution: str) -> float:
    return seconds * VIDEO_TOKENS[resolution] * VIDEO_PRICE


# ---- Google ----
async def _interact(body: dict, kind: str) -> tuple[bytes, dict]:
    headers = {"x-goog-api-key": config.GEMINI_API_KEY, "Api-Revision": "2026-05-20"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=20), headers=headers, follow_redirects=True) as client:
        res = await client.post(f"{API}/interactions", json=body)
        if res.status_code >= 400:
            try:
                reason = res.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                reason = res.reason_phrase
            raise ValueError(f"Google answered with error {res.status_code}: {reason[:300]}")
        data = res.json()
        blocks = [b for s in data.get("steps", []) if s.get("type") == "model_output"
                  for b in s.get("content", []) if b.get("type") == kind]
        if not blocks:
            raise ValueError(f"Google returned no {kind}. It may have refused the prompt. Change the prompt and run it again.")
        if blocks[-1].get("data"):
            return base64.b64decode(blocks[-1]["data"]), data.get("usage") or {}
        found = re.search(r"files/([A-Za-z0-9_-]+)", blocks[-1].get("uri", ""))
        if not found:
            raise ValueError("Google returned a file address that this app does not know.")
        for _ in range(60):
            state = (await client.get(f"{API}/files/{found[1]}")).json().get("state")
            if state == "ACTIVE":
                break
            if state == "FAILED":
                raise ValueError("Google could not finish the file.")
            await asyncio.sleep(5)
        file = await client.get(f"{API}/files/{found[1]}:download", params={"alt": "media"})
        file.raise_for_status()
        return file.content, data.get("usage") or {}


def _image_part(path: Path) -> dict:
    return {"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(path.read_bytes()).decode()}


async def create_image(prompt: str, photos: list[Path]) -> bytes:
    body = {"model": config.IMAGE_MODEL, "input": [{"type": "text", "text": prompt}, *map(_image_part, photos)],
            "response_format": {"type": "image", "aspect_ratio": "9:16", "image_size": "1K"}}
    return (await _interact(body, "image"))[0]


async def _gemini_video(image: Path, prompt: str, seconds: int, resolution: str) -> tuple[bytes, float]:
    body = {"model": config.VIDEO_MODEL, "input": [_image_part(image), {"type": "text", "text": "<FIRST_FRAME> " + prompt}],
            "generation_config": {"video_config": {"task": "image_to_video"}},
            "response_format": {"type": "video", "aspect_ratio": "9:16", "resolution": resolution, "duration": f"{seconds}s"}}
    data, usage = await _interact(body, "video")
    tokens = usage.get("total_output_tokens")
    return data, tokens * VIDEO_PRICE if tokens else None


async def create_video(image: Path, prompt: str, seconds: int, resolution: str, model: str, *, audio: bool = False,
                       job: dict | None = None, note=lambda **_: None) -> tuple[bytes, float | None]:
    """Turn a picture into a 9:16 clip with the chosen model (prices.py). Returns the video and its real cost; None if the service
    does not say what it cost. Without audio, sound that a model adds anyway is removed.
    Do not call this directly: flows.Tools.video() also checks the budget, books the cost and picks up unfinished jobs."""
    m = prices.model(model, audio)
    if m["provider"] == "gemini":
        data, cost = await _gemini_video(image, prompt, seconds, resolution)
    else:
        make = {"openrouter": providers.openrouter, "fal": providers.fal}[m["provider"]]
        data, cost = await make(image, prompt, seconds, resolution, m, audio, job or {"key": secrets.token_hex(16)}, note)
    return data if audio else await asyncio.to_thread(without_sound, data), cost


def without_sound(data: bytes) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        source, out = Path(folder) / "in.mp4", Path(folder) / "out.mp4"
        source.write_bytes(data)
        if not probe(source)[1]:
            return data
        _ffmpeg("-y", "-i", str(source), "-map", "0:v", "-c", "copy", "-movflags", "+faststart", str(out))
        return out.read_bytes()


# ---- pictures on this computer ----
def clean_photo(data: bytes, out: Path) -> None:
    """Re-encode an uploaded photo. This proves it is an image and removes hidden data such as the location."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1600, 1600))
            im.save(out, "JPEG", quality=90)
    except (OSError, ValueError, Image.DecompressionBombError) as err:
        raise ValueError("This file is not a photo the app can read. Use JPG, PNG or WebP.") from err


def placeholder(text: str, photo: Path | None, out: Path) -> None:
    """A free stand-in picture for demo mode. It is clearly marked as an example."""
    im = (ImageOps.fit(Image.open(photo).convert("RGB"), (768, 1376)) if photo
          else Image.linear_gradient("L").resize((768, 1376)))
    if not photo:
        im = ImageOps.colorize(im, "#2a1a12", "#b98a5e")
    draw = ImageDraw.Draw(im)
    if not photo:
        draw.rounded_rectangle((110, 560, 658, 800), 60, fill="#8a5a36", outline="#5d3a20", width=6)
        draw.text((384, 680), text, font=ImageFont.truetype(FONT, 54), fill="#2a1a12", anchor="mm")
    draw.text((384, 1330), "EXAMPLE PICTURE, NO AI USED", font=ImageFont.truetype(FONT, 26), fill="white", anchor="mm")
    im.save(out, "JPEG", quality=90)


# ---- cutting ----
def _ffmpeg(*args: str) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    run = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=flags)
    if run.returncode and args[-1] != "probe":
        raise ValueError("The video could not be cut: " + run.stderr.strip()[-300:])
    return run.stderr


def describe(path: Path) -> str:
    """What ffmpeg says about a file: length, picture, sound."""
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stderr


def probe(path: Path) -> tuple[float, bool]:
    """Returns (seconds, has sound). Raises ValueError if the file is not a video."""
    text = describe(path)
    found = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if not found or "Video:" not in text:
        raise ValueError("This file is not a video the app can read. Use MP4.")
    return int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3]), "Audio:" in text


def _wrap(draw, text: str, font, width: int) -> str:
    """Use as few lines as possible, then make them about equally long so no single word is left over."""
    best = _fill(draw, text, font, width)
    while width > 200 and len(narrower := _fill(draw, text, font, width - 10)) == len(best):
        if max(draw.textlength(x, font=font) for x in narrower) > width - 10:
            break
        best, width = narrower, width - 10
    return "\n".join(best)


def _fill(draw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=font) > width:
            lines, line = [*lines, line], word
        else:
            line = trial
    return [*lines, line]


def _card(text: str, out: Path, small: str = "", end: bool = False) -> None:
    im = Image.new("RGBA", SIZE, (15, 10, 8, 205) if end else (0, 0, 0, 0))
    draw, font = ImageDraw.Draw(im), ImageFont.truetype(FONT, 62 if end else 52)
    # TikTok covers the bottom and the right edge with its own buttons, so the text stays in the upper middle.
    draw.multiline_text((SIZE[0] / 2, 560 if end else 300), _wrap(draw, text, font, 560), font=font, fill="white", anchor="mm",
                        align="center", spacing=14, stroke_width=0 if end else 3, stroke_fill=(20, 12, 8, 220))
    if small:
        font = ImageFont.truetype(FONT, 36)
        draw.multiline_text((SIZE[0] / 2, 690), _wrap(draw, small, font, 560), font=font, fill="#f0d9bd", anchor="mm", align="center")
    im.save(out)


def add_intro(front: Path, source: Path, out: Path) -> None:
    """Put a still picture that moves slowly in front of a clip (or another still). The sound starts with the clip."""
    w, h = SIZE
    still = source.suffix.lower() in (".jpg", ".png")
    seconds, sound = (8.0, False) if still else probe(source)
    seconds = min(seconds, 15.0 - INTRO)

    def zoom(i):
        return (f"[{i}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                f"zoompan=z='1+0.0005*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=30,setsar=1,format=yuv420p[v{i}]")

    main = zoom(1) if still else (f"[1:v]trim=duration={seconds},setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio=increase,"
                                  f"crop={w}:{h},fps=30,setsar=1,format=yuv420p[v1]")
    graph = [zoom(0), main, "[v0][v1]concat=n=2:v=1:a=0[v]"]
    if sound:
        graph.append(f"[1:a]atrim=duration={seconds},asetpts=PTS-STARTPTS,adelay={int(INTRO * 1000)}:all=1[a]")
    source_args = ["-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", str(source)] if still else ["-i", str(source)]
    _ffmpeg("-y", "-loop", "1", "-framerate", "30", "-t", str(INTRO), "-i", str(front), *source_args, "-filter_complex", ";".join(graph),
            "-map", "[v]", *(["-map", "[a]", "-c:a", "aac"] if sound else []), "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
            str(out))


def cut(source: Path, lines: list[str], name: str, question: str, out: Path) -> None:
    """Turn a clip or a still picture into a 9:16 video with text on screen and an end card."""
    still = source.suffix.lower() in (".jpg", ".png")
    seconds, sound = (8.0, False) if still else probe(source)
    seconds = min(seconds, 15.0)
    total = seconds + END_CARD
    cards, step = [], seconds / max(len(lines), 1)
    try:
        for i, line in enumerate(lines):
            path = out.with_name(f"{out.stem}_card{i}.png")
            _card(line, path)
            cards.append((path, i * step + 0.15, (i + 1) * step - 0.1))
        path = out.with_name(f"{out.stem}_end.png")
        _card(name, path, question, end=True)
        cards.append((path, seconds, total + 1))

        w, h = SIZE
        fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        if still:
            base = (f"[0:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                    f"zoompan=z='1+0.0005*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=30")
        else:
            base = f"[0:v]trim=duration={seconds},{fit},fps=30"
        graph = [f"{base},setsar=1,tpad=stop_mode=clone:stop_duration={END_CARD}[v0]"]
        for i, (_, start, stop) in enumerate(cards):
            graph.append(f"[v{i}][{i + 1}:v]overlay=enable='between(t,{start:.2f},{stop:.2f})'[v{i + 1}]")
        if sound:
            graph.append(f"[0:a]atrim=duration={seconds},afade=t=out:st={max(seconds - 0.8, 0):.2f}:d=0.8,apad[a]")
        else:
            graph.append("anullsrc=r=44100:cl=stereo[a]")
        source_args = ["-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", str(source)] if still else ["-i", str(source)]
        _ffmpeg("-y", *source_args, *(a for c in cards for a in ("-i", str(c[0]))), "-filter_complex", ";".join(graph),
                "-map", f"[v{len(cards)}]", "-map", "[a]", "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(out))
    finally:
        for path, *_ in cards:
            path.unlink(missing_ok=True)
