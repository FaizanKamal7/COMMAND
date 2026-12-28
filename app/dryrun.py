"""Free stand-ins for paid media, used in dry run and without a Google key: a labelled placeholder picture per
scene (the engraving scene shows the engraving text, so the text check can be tested) and a silent placeholder clip."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import editor, endcard

COLOURS = {"hook": ("#3b2a20", "#c58b5a"), "problem": ("#2b2f33", "#8a9aa6"), "discovery": ("#1d1d1f", "#6b5a4d"),
           "product": ("#2a1a10", "#b07a46"), "engraving": ("#3a2616", "#d9b48a"), "reaction": ("#3c2a2a", "#d39a7c"),
           "payoff": ("#24312a", "#9cbf9f")}
FONT = editor.FONTS / "Montserrat-ExtraBold.ttf"


def scene_picture(scene_id: str, role: str, out: Path, engraving: list[str] | None = None, note: str = "") -> None:
    dark, light = COLOURS.get(role, ("#222222", "#888888"))
    im = ImageOps.colorize(Image.linear_gradient("L").resize((768, 1376)), dark, light)
    draw = ImageDraw.Draw(im)
    draw.text((384, 300), scene_id, font=ImageFont.truetype(str(FONT), 150), fill="white", anchor="mm")
    draw.text((384, 430), role.upper(), font=ImageFont.truetype(str(FONT), 56), fill="white", anchor="mm")
    if engraving:
        draw.rounded_rectangle((60, 600, 708, 860), 40, fill="#c9a27c", outline="#7d5636", width=6)
        for i, line in enumerate(engraving):
            size = 44 if len(line) <= 22 else 36
            endcard.line_with_hearts(draw, line, ImageFont.truetype(str(FONT), size), size, 690 + i * 80, 384, "#2a1a12")
    if note:
        draw.text((384, 1000), note[:40], font=ImageFont.truetype(str(FONT), 30), fill="white", anchor="mm")
    draw.text((384, 1320), "PLACEHOLDER, NO AI USED", font=ImageFont.truetype(str(FONT), 26), fill="white", anchor="mm")
    im.save(out, "JPEG", quality=88)


def silent_clip(picture: Path, out: Path, seconds: int = 8, audio: bool = False) -> None:
    """A 720p clip made from the scene picture with a slow zoom; with audio it gets a silent sound track."""
    w, h = 720, 1280
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          f"zoompan=z='1+0.0008*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=24,format=yuv420p")
    sound = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"] if audio else []
    editor._run(["-loop", "1", "-framerate", "24", "-i", str(picture), *sound, "-vf", vf, "-t", str(seconds), "-c:v", "libx264",
                 "-preset", "ultrafast", "-crf", "26", *(["-c:a", "aac", "-shortest"] if audio else []), str(out)])
