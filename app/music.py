"""The music library: background tracks you own and use again. Free and local; music_providers.py makes the tracks.

    files/<workspace>/music/<id>/original.*   the file as it came in
                                 track.wav    the same music at -14 LUFS, at most 60 s, its end blended into its start so it loops
                                 music.yaml   mood, bpm, seconds, provider, model, prompt, licence, cost, date, ...

A video plan only names a mood. pick() chooses the track and items() puts it on the timeline (timeline.py)."""
import datetime
import json
import re
import secrets
import shutil
from pathlib import Path

import yaml

from . import editor, timeline, tts

# mood: (what the music model is asked for, usual speed). Prompts are built from these words only. There is no free text on
# purpose, so the name of an artist or a song can never get into a prompt.
MOODS = {
    "warm": ("warm, gentle and sincere", 90), "romantic": ("tender, romantic and intimate", 76),
    "funny": ("playful, light-hearted and quirky", 112), "cosy": ("cosy, calm and homely", 80),
    "uplifting": ("bright, hopeful and uplifting", 108), "christmas": ("festive, wintry and heart-warming, original melody", 92),
    "elegant": ("elegant, modern and luxurious, soft piano over a restrained deep electronic beat, like a watch commercial,", 96)}
INSTRUMENTS = ("fingerpicked acoustic guitar with soft upright bass", "felt piano with light strings",
               "ukulele, soft hand percussion and glockenspiel", "mellow electric piano with brushed drums")
FORBIDDEN = re.compile(r"music\s*-?_?gen\b|stable[\s_-]*audio|\byue\b", re.I)  # not allowed for commercial use
ACE_STEP = "ACE-Step 1.5"  # the only ACE Music web model whose free songs may be used commercially
DRY = "dry-run"
LUFS, SEAM, SHORTEST, LONGEST = -14, 1.5, 20, 60
ID = re.compile(r"[a-z]{3,12}-[0-9a-f]{8}")

# Volume on the timeline, dB. Tracks and voice are both at -14 LUFS, so these are also the distance to the voice.
PAUSE, TALK, END_CARD = -18, -24, -12


def sound_format(data: bytes) -> str:
    """mp3, wav, flac, ogg or mp4, read from the first bytes. Anything else is refused, so ffmpeg never opens playlists."""
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE6 == 0xE2):
        return "mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[4:8] == b"ftyp":
        return "mp4"
    kind = {b"fLaC": "flac", b"OggS": "ogg"}.get(data[:4])
    if not kind:
        raise ValueError("This is not a music file the app can read (MP3, WAV, FLAC, OGG or M4A).")
    return kind


def check(mood: str, bpm: int) -> None:
    if mood not in MOODS:
        raise ValueError(f"Unknown mood. Choose one of: {', '.join(MOODS)}.")
    if not 40 <= bpm <= 220:
        raise ValueError("The speed must be 40 to 220 bpm.")


def prompt(mood: str, bpm: int, variation: int = 0) -> str:
    check(mood, bpm)
    return (f"Instrumental only, no vocals, no voices, no humming. A {MOODS[mood][0]} background track for a short video, "
            f"{INSTRUMENTS[variation % len(INSTRUMENTS)]}, about {bpm} BPM, steady level from the first second, no intro, no big ending, "
            "suitable for looping.")


# ---- files ----
def folder(files: Path) -> Path:
    return files / "music"


def _dir(files: Path, track_id: str) -> Path:
    path = folder(files) / track_id
    if not ID.fullmatch(track_id) or not (path / "music.yaml").is_file():
        raise LookupError("This track does not exist.")
    return path


def tracks(files: Path) -> list[dict]:
    """Every track, newest first."""
    found = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in folder(files).glob("*/music.yaml") if ID.fullmatch(p.parent.name)]
    return sorted(found, key=lambda t: (t["date"], t["id"]), reverse=True)


def _save(path: Path, info: dict) -> None:
    temp = path / "music.new"
    temp.write_text(yaml.safe_dump(info, allow_unicode=True, sort_keys=False), encoding="utf-8")
    temp.replace(path / "music.yaml")


def _loudness(path: Path) -> float:
    log = editor._run(["-i", str(path), "-af", "loudnorm=print_format=json", "-f", "null", "-"])
    return float(json.loads(log[log.rindex("{"):log.rindex("}") + 1])["input_i"])


def _prepare(original: Path, kind: str, out: Path) -> float:
    """Write track.wav and return its length in seconds."""
    raw = out.with_name("raw.wav")
    try:
        editor._run(["-f", kind, "-i", str(original), "-map", "0:a:0", "-t", str(LONGEST), "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(raw)])
        length = tts.seconds(raw)
        if length < SHORTEST:
            raise ValueError(f"The track is only {length:.0f} s long. It must be at least {SHORTEST} s.")
        loud = _loudness(raw)
        if not loud > -50:  # also true for -inf
            raise ValueError("The track is silent.")
        a, z = SEAM, length - SEAM
        editor._run(["-i", str(raw), "-filter_complex",
                     f"[0:a]asplit=3[m][t][h];[m]atrim={a}:{z},asetpts=PTS-STARTPTS[mid];"
                     f"[t]atrim=start={z},asetpts=PTS-STARTPTS,afade=t=out:d={a}:curve=qsin[tail];"
                     f"[h]atrim=0:{a},afade=t=in:d={a}:curve=qsin[head];[tail][head]amix=inputs=2:normalize=0[seam];"
                     f"[mid][seam]concat=n=2:v=0:a=1,volume={LUFS - loud:.2f}dB,alimiter=limit=0.89:level=false[a]",
                     "-map", "[a]", "-ar", "48000", "-c:a", "pcm_s16le", str(out)])
        return tts.seconds(out)
    finally:
        raw.unlink(missing_ok=True)


def add(files: Path, data: bytes, *, mood: str, bpm: int, provider: str, model: str, licence: str, prompt: str = "", cost: float = 0.0,
        note: str = "", kept: bool = False) -> dict:
    """Put a track into the library. A track is used in videos only after you keep it."""
    check(mood, bpm)
    if FORBIDDEN.search(f"{model} {note}"):
        raise ValueError("Music from MusicGen, Stable Audio Open or YuE may not be used commercially.")
    kind = sound_format(data)
    track_id = f"{mood}-{secrets.token_hex(4)}"
    path = folder(files) / track_id
    path.mkdir(parents=True)
    try:
        original = path / f"original.{'m4a' if kind == 'mp4' else kind}"
        original.write_bytes(data)
        seconds = _prepare(original, kind, path / "track.wav")
        info = {"id": track_id, "file": f"music/{track_id}/track.wav", "original": original.name, "mood": mood, "bpm": bpm,
                "seconds": round(seconds, 2), "provider": provider, "model": model, "prompt": prompt, "licence": licence, "note": note,
                "cost": cost, "lufs": LUFS, "date": datetime.datetime.now().isoformat(timespec="seconds"), "kept": kept, "uses": 0}
        _save(path, info)
        return info
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise


def upload(files: Path, data: bytes, *, mood: str, bpm: int, model: str, note: str = "") -> dict:
    """A track you made in the ACE Music web app. Free songs from its other models are for personal use only."""
    if model != ACE_STEP:
        raise ValueError(f"Only tracks made with {ACE_STEP} can be used: on the free plan, songs from the other ACE Music models "
                         "are for personal use only.")
    return add(files, data, mood=mood, bpm=bpm, provider="upload", model=model, note=note.strip()[:300], kept=True,
               licence="Made in the ACE Music web app with ACE-Step 1.5. Its terms (version 2026-11-01, section 4.2) allow commercial "
                       "use; naming the source is not required.")


def keep(files: Path, track_id: str, kept: bool = True) -> dict:
    path = _dir(files, track_id)
    info = {**yaml.safe_load((path / "music.yaml").read_text(encoding="utf-8")), "kept": kept}
    _save(path, info)
    return info


def used(files: Path, track_id: str) -> None:
    """Count a finished video, so the next one gets another track."""
    path = _dir(files, track_id)
    info = yaml.safe_load((path / "music.yaml").read_text(encoding="utf-8"))
    _save(path, {**info, "uses": info["uses"] + 1})


def remove(files: Path, track_id: str) -> None:
    shutil.rmtree(_dir(files, track_id))


# ---- in a video ----
def pick(files: Path, mood: str, live: bool) -> dict | None:
    """The kept track of this mood that was used least, or None. A placeholder never gets into a live video."""
    fits = [t for t in tracks(files) if t["kept"] and t["mood"] == mood and not (live and t["provider"] == DRY)]
    return min(fits, key=lambda t: (t["uses"], t["date"], t["id"]), default=None)


def without(tl: dict, files: Path, video: Path, out: Path) -> None:
    """The finished video without its music. The picture is copied; only the sound is mixed again, over a small empty picture."""
    from . import render
    blank = {**tl, "canvas": {**tl["canvas"], "width": 108, "height": 192}, "transitions": [],
             "items": [timeline.shot("blank", "color", 0, tl["canvas"]["frames"], color="#000000"), *(i for i in tl["items"] if i["kind"] == "audio")]}
    sound, part = out.with_suffix(".sound.mp4"), out.with_suffix(".part.mp4")
    try:
        render.render(blank, files, sound, music=False)
        editor._run(["-i", str(video), "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(part)])
        part.replace(out)
    finally:
        sound.unlink(missing_ok=True)
        part.unlink(missing_ok=True)


def items(track: dict, voices: list[dict], total: int, end_card: int) -> list[dict]:
    """The track for the timeline: quiet in pauses, quieter under the voice, louder on the end card. Frames everywhere;
    voices are timeline sounds and need their length."""
    if any(v["frames"] is None for v in voices):
        raise ValueError("The music needs the length of every voice line.")
    keys = [k for k in timeline.duck(voices, 0, end_card, db=TALK - PAUSE) if k["frame"] < end_card]
    keys += [{"frame": end_card, "db": keys[-1]["db"] if keys else 0}, {"frame": min(end_card + 12, total), "db": END_CARD - PAUSE}]
    return [timeline.sound("music", "music", 0, track["file"], frames=total, volume=PAUSE, loop=True, fade_in=10, fade_out=24, keyframes=keys)]
