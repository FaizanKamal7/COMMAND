"""Turns what the browser editor exported into the final files: checks, loudness, and the version without music. The picture
is never encoded again. No AI is called here."""
import json
import re
from pathlib import Path

from . import freecut, media

LUFS, PEAK = -14.0, -1.5
FORMAT = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart"]


def check(path: Path, tl: dict) -> list[str]:
    """What is wrong with an exported video. Empty if it is fine."""
    try:
        f = freecut.facts(path)
    except ValueError as err:
        return [str(err)]
    canvas, bad = tl["canvas"], []
    size, want = f"{f['width']}x{f['height']}", f"{canvas['width']}x{canvas['height']}"
    if size != want:
        bad.append(f"The picture is {size} instead of {want}.")
    if abs(f["fps"] - canvas["fps"]) > .01:
        bad.append(f"It has {f['fps']:g} pictures per second instead of {canvas['fps']}.")
    if f["codec"] != "h264":
        bad.append(f"The video format is {f['codec']} instead of H.264.")
    if f["audio"] not in ("aac", ""):
        bad.append(f"The sound format is {f['audio']} instead of AAC.")
    if abs(f["seconds"] - canvas["frames"] / canvas["fps"]) > .1:
        bad.append(f"It is {f['seconds']:.2f} seconds long instead of {canvas['frames'] / canvas['fps']:.2f}.")
    return bad


def loudness(path: Path) -> dict:
    """{"input_i": loudness in LUFS, "input_tp": true peak in dB, ...} of a file."""
    text = media._ffmpeg("-i", str(path), "-vn", "-af", f"loudnorm=I={LUFS}:TP={PEAK}:LRA=11:print_format=json", "-f", "null", "-")
    return json.loads(re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", text)[0])


def level(picture: Path, sound: Path, out: Path, frames: int, fps: int) -> dict:
    """picture's video, untouched, with the sound at -14 LUFS. Returns the loudness that the finished file really has."""
    seconds, now = frames / fps, loudness(sound) if freecut.facts(sound)["audio"] else None
    if now is None or now["input_i"] in ("-inf", "inf") or float(now["input_i"]) < -65:  # silence
        chain, source = "anull", ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"] if now is None else ["-i", str(sound)]
    else:
        # a little below the allowed peak, because AAC moves the peaks slightly
        chain, source = (f"loudnorm=I={LUFS}:TP={PEAK - .5}:LRA=11:linear=true:measured_I={now['input_i']}:measured_TP={now['input_tp']}:"
                         f"measured_LRA={now['input_lra']}:measured_thresh={now['input_thresh']}:offset={now['target_offset']}"), ["-i", str(sound)]
    part = out.with_suffix(".part.mp4")
    part.unlink(missing_ok=True)
    try:
        media._ffmpeg("-i", str(picture), *source, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", f"{chain},aresample=48000,apad",
                      "-t", f"{seconds:.3f}", *FORMAT, str(part))
        after = loudness(part)
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    return {"lufs": None if "inf" in after["input_i"] else float(after["input_i"]), "peak": None if "inf" in after["input_tp"] else float(after["input_tp"])}


def finish(tl: dict, full: Path, quiet: Path | None, folder: Path, name: str) -> dict:
    """Write <name>.mp4 and <name>-nomusic.mp4. quiet: the sound without music; None if the video has no music."""
    if bad := check(full, tl):
        raise ValueError(" ".join(bad))
    n, fps = tl["canvas"]["frames"], tl["canvas"]["fps"]
    if quiet and abs(freecut.facts(quiet)["seconds"] - n / fps) > .1:
        raise ValueError("The sound without music has another length than the video.")
    out = {"music": level(full, full, folder / f"{name}.mp4", n, fps)}
    if quiet:
        out["nomusic"] = level(full, quiet, folder / f"{name}-nomusic.mp4", n, fps)
    for file in (folder / f"{name}.mp4", *([folder / f"{name}-nomusic.mp4"] if quiet else [])):
        if bad := check(file, tl):
            raise ValueError(" ".join(bad))
    return out
