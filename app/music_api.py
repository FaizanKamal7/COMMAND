"""The Music page: upload, generate, listen, keep or delete. The library itself is music.py."""
import asyncio
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import config, flows, music, timeline
from . import music_providers as mp

router = APIRouter()
ONE = asyncio.Lock()  # one track at a time, so the budget check always sees the track before


class NewTrack(BaseModel):
    provider: str = Field(max_length=40)
    mood: str = Field(max_length=20)
    bpm: int = Field(ge=40, le=220)


class Rules(BaseModel):
    allow_paid: bool


class Keep(BaseModel):
    kept: bool


def _space(ws: str):
    from . import main
    return main.styled(ws)[0]


def _tools(w) -> flows.Tools:
    from . import main
    return main.story_tools(w)


def allow_paid(w) -> bool:
    """The setting "allow paid music". Off until you switch it on."""
    return w.store.settings("_music").get("allow_paid") is True


@lru_cache(maxsize=500)
def _song_video(folder: Path, version: int) -> str:
    """The video file a version was saved for, if it has music. A saved version never changes."""
    tl = timeline.load(folder, version)
    return tl["version"].get("video", "") if any(i["track"] == "music" for i in tl["items"]) else ""


def without_music(w, item: dict) -> int | None:
    """For an outbox item: the video version that has music, so it can also be loaded without. None if there is none."""
    folder = w.store.files / "videos" / str(item["run_id"])
    return next((n for n in timeline.versions(folder) if item.get("file") and _song_video(folder, n) == item["file"]), None)


@router.get("/api/ws/{ws}/music")
async def listing(ws: str):
    w = _space(ws)
    paid, local = allow_paid(w), await mp.local_ready()
    return {"tracks": await asyncio.to_thread(music.tracks, w.store.files), "moods": {k: v[1] for k, v in music.MOODS.items()},
            "providers": [{"id": k, "label": p["label"], "price": p["price"]} for k, p in mp.PROVIDERS.items()
                          if (paid or not p["price"]) and (local or k != "local-acestep")],
            "default": mp.DEFAULT, "allow_paid": paid, "dry_run": config.DRY_RUN, "has_key": bool(mp.openrouter_key()),
            "upload_model": music.ACE_STEP, "live": config.live_media()}


@router.post("/api/ws/{ws}/music/settings")
def save_rules(ws: str, body: Rules):
    _space(ws).store.save_settings("_music", body.model_dump())
    return {"ok": True}


@router.post("/api/ws/{ws}/music/upload")
async def upload(ws: str, request: Request, mood: str, bpm: int, model: str, note: str = ""):
    from . import main
    w = _space(ws)
    data = await main.receive(request, 40)
    try:
        return await asyncio.to_thread(music.upload, w.store.files, data, mood=mood, bpm=bpm, model=model, note=note)
    except ValueError as err:
        raise HTTPException(422, str(err))


@router.post("/api/ws/{ws}/music/generate")
async def generate(ws: str, body: NewTrack):
    """One track. The page calls this once per track, so finished tracks stay if a later one fails."""
    w = _space(ws)
    async with ONE:
        price = mp.PROVIDERS.get(body.provider, {}).get("price", 0) if not config.DRY_RUN else 0
        paid, t = allow_paid(w), _tools(w)
        try:
            if price and paid:
                t.can_spend(price)
            made = await mp.generate(body.provider, body.mood, body.bpm, len(music.tracks(w.store.files)), allow_paid=paid)
            if made["cost"]:  # booked before the file is checked: it is paid either way
                t.spent(made["model"], made["cost"], "music")
            return await asyncio.to_thread(music.add, w.store.files, mood=body.mood, bpm=body.bpm, **made)
        except (ValueError, flows.Blocked) as err:
            raise HTTPException(409, str(err))


@router.post("/api/ws/{ws}/music/{track}/keep")
def keep(ws: str, track: str, body: Keep):
    return music.keep(_space(ws).store.files, track, body.kept)


@router.post("/api/ws/{ws}/music/{track}/remove")
def remove(ws: str, track: str):
    music.remove(_space(ws).store.files, track)
    return {"ok": True}
