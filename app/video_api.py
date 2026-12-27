"""Finished videos: their versions, downloads, and the browser editor under /editor/ (FreeCut, built by editor/build.py).
Editing and rendering happen on your computer and cost nothing. Nothing here calls an AI."""
import asyncio
import gzip
import json
import re
import secrets
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from . import bots, finish, freecut, kdenlive, render, timeline

router = APIRouter()
APP = Path(__file__).parent / "static" / "freecut"
ADDED = (".jpg", ".jpeg", ".png", ".webp", ".mp4", ".webm", ".mov", ".wav", ".mp3", ".m4a", ".ogg")
HEADERS = {  # what the editor page needs and may do: fast video decoding, and no connection to any other website
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp",
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' blob:; worker-src 'self' blob:; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob: data:; font-src 'self' data:; "
                               "connect-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}
LOCKS: dict[str, asyncio.Lock] = {}


def headers(path: str) -> dict:
    """Extra headers for the pages of the editor."""
    if not path.startswith("/editor/"):
        return {}
    return HEADERS | ({"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("/editor/_app/assets/") else {})


class Video:
    """The folder files/videos/<run id>/ of one video."""

    def __init__(self, ws: str, run: int):
        if ws not in bots.ALL:
            raise LookupError("Workspace not found.")
        self.ws, self.run, self.store = ws, run, bots.ALL[ws].store
        self.id, self.files = f"{ws}-{run}", self.store.files
        self.folder = self.files / "videos" / str(run)

    @classmethod
    def find(cls, ident: str) -> "Video":
        if not (m := re.fullmatch(r"([a-z0-9_-]{1,60})-(\d{1,9})", ident)):
            raise LookupError("Video not found.")
        return cls(m[1], int(m[2]))

    @property
    def lock(self) -> asyncio.Lock:
        return LOCKS.setdefault(self.id, asyncio.Lock())

    @property
    def title(self) -> str:
        return (self.store.run(self.run) or {}).get("title") or f"Video {self.run}"

    @property
    def latest(self) -> int:
        if not (known := timeline.versions(self.folder)):
            raise LookupError("This video has no timeline yet.")
        return known[-1]

    def path(self, version: int, ending: str) -> Path:
        return self.folder / f"v{version:04d}{ending}"

    def media(self) -> dict[str, str]:
        path = self.folder / "media.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def add_media(self, files: dict[str, str]) -> None:
        _write(self.folder / "media.json", {**self.media(), **files})

    def project(self, version: int) -> dict:
        """The FreeCut project of a version. For a version made by the app it is written when it is opened the first time."""
        path = self.path(version, ".freecut.json")
        if not path.exists():
            project, files = freecut.write(timeline.load(self.folder, version), self.files, self.folder, self.id, self.title)
            self.add_media(files)
            _write(path, project)
        return json.loads(path.read_text(encoding="utf-8"))

    def draft(self) -> dict | None:
        path = self.folder / "draft.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return data["project"] if data.get("base") == self.latest else None

    def old_file(self) -> str | None:
        """The finished video of a run from before timelines were kept."""
        name = str((self.store.run(self.run) or {}).get("ctx", {}).get("video") or "")
        return name if re.fullmatch(r"run\d+-[0-9a-f]+\.mp4", name) and (self.files / name).is_file() else None

    def final(self, version: int, music: bool) -> Path | None:
        """The finished file of a version, or None if it has not been made yet."""
        tl = timeline.load(self.folder, version)
        made = self.path(version, ".mp4")
        if tl["version"]["source"] != "editor":
            made = self.files / tl["version"]["video"]
        has_music = bool(freecut.music_tracks(p := self.project(version)) and _songs(p)) if tl["version"]["source"] == "editor" \
            else any(i["track"] == "music" for i in tl["items"])
        if not music and has_music:
            made = self.path(version, "-nomusic.mp4")
        return made if made.is_file() else None

    def describe(self) -> dict:
        rows = []
        for v in reversed(timeline.versions(self.folder)):
            tl = timeline.load(self.folder, v)
            facts = self.path(v, ".final.json")
            rows.append({"version": v, "source": tl["version"]["source"], "notes": tl["version"].get("notes", []), "from": tl["version"].get("from"),
                         "seconds": round(tl["canvas"]["frames"] / tl["canvas"]["fps"], 1), "ready": self.final(v, True) is not None,
                         "sound": json.loads(facts.read_text(encoding="utf-8")) if facts.exists() else None,
                         "music": any(i["track"] == "music" for i in tl["items"]), "created": int(self.path(v, ".json").stat().st_mtime)})
        return {"id": self.id, "run": self.run, "title": self.title, "versions": rows, "old": None if rows else self.old_file(),
                "draft": bool(rows) and self.draft() is not None, "editor": (APP / "index.html").exists()}


def _songs(project: dict) -> list[str]:
    used = {i["trackId"] for i in project["timeline"]["items"]}
    return [t for t in freecut.music_tracks(project) if t in used]


def _write(path: Path, data: dict) -> None:
    part = path.with_suffix(f".{secrets.token_hex(4)}.part")
    part.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    part.replace(path)


async def _receive(request: Request, path: Path, limit_mb: int) -> None:
    size = 0
    try:
        with path.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit_mb * 1_000_000:
                    raise HTTPException(413, f"The file is larger than {limit_mb} MB.")
                f.write(chunk)
        if not size:
            raise HTTPException(400, "The file is empty.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise


# ---- the editor page ----
LOADING = APP.parent / "editor-loading.js"
SMALLER = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".wasm": "application/wasm", ".svg": "image/svg+xml"}
# Without scripts and before they arrive there is already something to read.
WAITING = ("""<div id="loading" style="position:fixed;inset:0;z-index:99999;display:grid;place-items:center;background:#111;color:#ddd;font:18px system-ui">
<p id="loading-text" role="status" style="max-width:32em;padding:0 1em;text-align:center">Loading the editor</p></div>
<script src="/editor/_app/loading.js"></script>""")


@lru_cache(maxsize=400)
def _small(path: Path, changed: float) -> bytes:
    return gzip.compress(path.read_bytes(), 6)


@router.get("/editor/_app/{name:path}")
def editor_file(name: str, request: Request):
    path = LOADING if name == "loading.js" else (APP / name).resolve()
    if path != LOADING and not path.is_relative_to(APP.resolve()) or not path.is_file():
        raise LookupError("File not found.")
    if path.suffix in SMALLER and "gzip" in request.headers.get("accept-encoding", ""):
        return Response(_small(path, path.stat().st_mtime), media_type=SMALLER[path.suffix], headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return FileResponse(path)


@router.get("/editor/finish/{ident}")
def finish_page(ident: str):
    return _page("headless.html", ident)


@router.get("/editor/{ident}")
def editor_page(ident: str):
    _page("index.html", ident)
    return HTMLResponse((APP / "index.html").read_text(encoding="utf-8").replace('<div id="root"></div>', f'{WAITING}\n<div id="root"></div>'))


def _page(name: str, ident: str) -> FileResponse:
    Video.find(ident).latest  # raises if there is no such video
    if not (APP / name).exists():
        raise HTTPException(409, "The editor has not been built yet. Run: .venv\\Scripts\\python editor\\build.py")
    return FileResponse(APP / name)


# ---- what the editor page reads and sends ----
class Saved(BaseModel):
    project: dict
    base: int
    draft: bool = False


@router.get("/api/editor/{ident}")
async def open_video(ident: str, saved: bool = False):
    v = Video.find(ident)

    def read() -> dict:
        version = v.latest
        project = v.project(version)
        if not saved:
            project = v.draft() or project
        files = {m: f for m, f in v.media().items() if (v.files / f).is_file()}
        if missing := freecut.media_used(project) - files.keys():
            raise HTTPException(409, f"{len(missing)} file(s) of this video are gone from the server.")
        return {"project": project, "version": version, "title": v.title, "back": f"/?ws={v.ws}&video={v.run}", "music": _songs(project),
                "media": [{"id": m, "url": f"/api/editor/{v.id}/media/{m}", "metadata": freecut.metadata(m, v.files / f)} for m, f in files.items()]}
    async with v.lock:
        return await asyncio.to_thread(read)


@router.get("/api/editor/{ident}/media/{media_id}")
def media_file(ident: str, media_id: str):
    v = Video.find(ident)
    name = v.media().get(media_id)
    if not name or not (v.files / name).is_file():
        raise LookupError("File not found.")
    return FileResponse(v.files / name)


@router.post("/api/editor/{ident}/media")
async def add_file(ident: str, media_id: str, name: str, request: Request):
    v, ending = Video.find(ident), Path(name).suffix.lower()
    v.latest
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", media_id):
        raise HTTPException(400, "Unknown file id.")
    if ending not in ADDED:
        raise HTTPException(409, f"{Path(name).name}: use a picture (JPG, PNG, WebP), a video (MP4, WebM, MOV) or a sound (WAV, MP3, M4A, OGG).")
    path = v.folder / f"added-{secrets.token_hex(6)}{ending}"
    await _receive(request, path, 500)
    try:
        await asyncio.to_thread(freecut.facts, path)
    except (ValueError, OSError):
        path.unlink(missing_ok=True)
        raise HTTPException(409, f"{Path(name).name} cannot be read.")
    async with v.lock:
        v.add_media({media_id: path.relative_to(v.files).as_posix()})
    return {"ok": True}


@router.post("/api/editor/{ident}/save")
async def save(ident: str, body: Saved):
    v = Video.find(ident)

    def write() -> dict:
        if body.base != v.latest:
            raise ValueError("This video was changed in another window in the meantime. Close this tab and open the video again.")
        project, before = body.project, v.project(body.base)
        if freecut.media_used(project) - v.media().keys():
            raise ValueError("A file of this project was not sent to the app. Save again.")
        if freecut.same(project, before):
            (v.folder / "draft.json").unlink(missing_ok=True)
            return {"version": body.base, "reload": False}
        _write(v.folder / "draft.json", {"base": body.base, "project": project})  # kept until the version is really saved
        if body.draft:
            return {"version": body.base, "reload": False}
        spread = freecut.spread(project, before)
        old = timeline.load(v.folder, body.base)
        old.pop("version")
        tl, notes = freecut.read(project, v.media(), old, before, v.files)
        number = timeline.save(v.folder, tl, {"source": "editor", "from": body.base, "notes": notes})
        _write(v.path(number, ".freecut.json"), project)
        (v.folder / "draft.json").unlink(missing_ok=True)
        return {"version": number, "reload": spread}
    async with v.lock:
        try:
            return await asyncio.to_thread(write)
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            raise HTTPException(409, str(err) if isinstance(err, ValueError) else "The editor sent a project the app cannot read.")


@router.post("/api/editor/{ident}/export")
async def export(ident: str, version: int, part: str, request: Request):
    v = Video.find(ident)
    if part not in ("full", "nomusic") or version not in timeline.versions(v.folder):
        raise LookupError("Video not found.")
    part_file = v.folder / f"receiving-{secrets.token_hex(4)}.part"
    await _receive(request, part_file, 1000)
    part_file.replace(v.path(version, "-full.export.mp4" if part == "full" else "-nomusic.export.wav"))
    return {"ok": True}


@router.post("/api/editor/{ident}/finish")
async def finish_video(ident: str, version: int):
    v = Video.find(ident)

    def make() -> dict:
        tl, project = timeline.load(v.folder, version), v.project(version)
        full, quiet = v.path(version, "-full.export.mp4"), v.path(version, "-nomusic.export.wav")
        music = bool(_songs(project))
        if not full.exists() or music and not quiet.exists():
            raise ValueError("The browser did not send all files. Make the final video again.")
        number = version
        if tl["version"]["source"] != "editor":  # the app's own video stays; this export becomes a version of its own
            info = {"source": "editor", "from": version, "notes": []}
            number = timeline.save(v.folder, {k: x for k, x in tl.items() if k != "version"}, info)
            _write(v.path(number, ".freecut.json"), project)
        result = finish.finish(tl, full, quiet if music else None, v.folder, f"v{number:04d}")
        _write(v.path(number, ".final.json"), result)
        full.unlink(missing_ok=True)
        quiet.unlink(missing_ok=True)
        return result
    async with v.lock:
        try:
            result = await asyncio.to_thread(make)
        except ValueError as err:
            raise HTTPException(409, str(err))
    loud = result["music"]["lufs"]
    return {"message": "The final video is ready" + (f", at {loud:.1f} LUFS" if loud is not None else ", without sound")
            + (", with and without music." if "nomusic" in result else "."), **result}


# ---- the videos page ----
@router.get("/api/ws/{ws}/videos")
def videos(ws: str):
    root = Video(ws, 0).files / "videos"
    runs = {int(p.name) for p in root.glob("*") if p.name.isdigit() and timeline.versions(p)}
    runs |= {m["run_id"] for m in bots.ALL[ws].store.media() if m["kind"] == "video"}
    out = [Video(ws, r).describe() for r in sorted(runs, reverse=True)[:60]]
    return [v for v in out if v["versions"] or v["old"]]


@router.get("/api/ws/{ws}/videos/{run}")
def video(ws: str, run: int):
    return Video(ws, run).describe()


@router.post("/api/ws/{ws}/videos/{run}/import")
async def import_old(ws: str, run: int):
    """Give an older finished video a timeline with one clip, so it can be cut in the editor. Its texts are part of the picture."""
    v = Video(ws, run)
    async with v.lock:
        if timeline.versions(v.folder):
            return v.describe()
        if not (name := v.old_file()):
            raise LookupError("This run has no finished video.")
        f = await asyncio.to_thread(freecut.facts, v.files / name)
        timeline.save(v.folder, timeline.flat(name, f["seconds"], (f["width"], f["height"]), bool(f["audio"])), {"source": "app", "video": name})
    return v.describe()


@router.get("/api/ws/{ws}/videos/{run}/file")
async def video_file(ws: str, run: int, version: int, music: bool = True, download: bool = False):
    v = Video(ws, run)
    async with v.lock:
        path = await asyncio.to_thread(v.final, version, music)
        if path is None:
            tl = timeline.load(v.folder, version)
            if tl["version"]["source"] == "editor" or music:
                raise HTTPException(409, "This version has no final video yet. Open the editor and click Make final video.")
            path = v.path(version, "-nomusic.mp4")
            part = path.with_suffix(".part.mp4")
            await asyncio.to_thread(render.render, tl, v.files, part, music=False)
            part.replace(path)
    return FileResponse(path, filename=_name(v, version, "" if music else "-without-music", "mp4") if download else None)


@router.get("/api/ws/{ws}/videos/{run}/kdenlive")
async def kdenlive_file(ws: str, run: int, version: int):
    v = Video(ws, run)
    out = v.path(version, ".kdenlive.zip")
    async with v.lock:
        tl = timeline.load(v.folder, version)
        if not out.exists():
            part = out.with_suffix(".part")
            await asyncio.to_thread(lambda: kdenlive.export(tl, v.project(version), v.media(), v.files, part))
            part.replace(out)
    return FileResponse(out, filename=_name(v, version, "-kdenlive", "zip"))


def _name(v: Video, version: int, extra: str, ending: str) -> str:
    return f"{re.sub(r'[^a-z0-9]+', '-', v.title.lower()).strip('-')[:40] or 'video'}-v{version}{extra}.{ending}"
