"""Which video models can be chosen, what they can do and what a clip costs, before anything is paid.

OpenRouter's list is loaded once a day and kept in data/video_models.json; config.VIDEO_MODELS is the fallback. Only models that
turn a picture into a 9:16 video, and whose price the app understands, are offered."""
import asyncio
import json
import logging
import time

import httpx

from . import config

log = logging.getLogger("prices")
LIST = "https://openrouter.ai/api/v1/videos/models"
DAY = 24 * 3600
FIELDS = ("name", "supported_durations", "supported_resolutions", "supported_aspect_ratios", "supported_frame_images", "generate_audio",
          "pricing_skus")
# 9:16 sizes. Models that charge per token count width x height x frames / 1024, at 24 frames a second.
SIZES = {"480p": (480, 854), "720p": (720, 1280), "1080p": (1080, 1920), "4K": (2160, 3840)}
ORDER = ("360p", "480p", "720p", "768p", "1080p", "1440p", "2K", "2160p", "4K")
DIRECT = "gemini/"  # Google's own API, not OpenRouter


# ---- OpenRouter's list ----
def _file():
    return config.DATA / "video_models.json"


def _cache() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data.get("models"), dict) and data["models"] else {}
    except (OSError, ValueError, AttributeError):
        return {}


def updated() -> float | None:
    """When the prices were loaded (seconds since 1970). None: the table in config.py is used."""
    return _cache().get("time")


async def refresh() -> None:
    """Load the list. It is public and free. If it cannot be read, the old prices stay."""
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(LIST)
        res.raise_for_status()
        found = {}
        for m in res.json()["data"]:
            if m["id"] in config.VIDEO_MODELS:
                switch = any("generate_audio" in (o.get("supported_parameters") or {}) for o in m.get("output_modalities") or [])
                found[m["id"]] = {**{k: m.get(k) for k in FIELDS}, "audio_switch": switch}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as err:
        raise ValueError(f"The price list could not be loaded ({type(err).__name__}). The old prices are still used.") from err
    if not found:
        raise ValueError("The price list has none of the models of this app. The old prices are still used.")
    config.DATA.mkdir(parents=True, exist_ok=True)
    temp = _file().with_suffix(".new")
    temp.write_text(json.dumps({"time": time.time(), "models": found}), encoding="utf-8")
    temp.replace(_file())


async def keep_fresh() -> None:
    while True:
        if time.time() - (updated() or 0) > DAY:
            try:
                await refresh()
            except ValueError as err:
                log.warning("%s", err)
        await asyncio.sleep(3600)


# ---- models ----
def _openrouter() -> list[dict]:
    out = []
    listed = _cache().get("models") or config.VIDEO_MODELS
    for mid in config.VIDEO_MODELS:
        m = listed.get(mid)
        if not m or "9:16" not in (m.get("supported_aspect_ratios") or []) or "first_frame" not in (m.get("supported_frame_images") or []):
            continue
        out.append({"id": mid, "provider": "openrouter", "name": config.VIDEO_MODELS[mid]["name"],
                    "durations": sorted(d for d in m.get("supported_durations") or [] if d > 0),
                    "resolutions": [r for r in ORDER if r in (m.get("supported_resolutions") or [])],
                    "audio": bool(m.get("generate_audio")), "audio_switch": bool(m.get("audio_switch")), "skus": m.get("pricing_skus") or {}})
    return out


def default_id() -> str:
    return DIRECT + config.VIDEO_MODEL


def models(audio: bool = False) -> list[dict]:
    """The models you can choose. audio: only those that make sound (the narrator of single_take is spoken by the video model)."""
    from .media import VIDEO_TOKENS
    out = [{"id": default_id(), "provider": "gemini", "name": "Gemini Omni, direct from Google", "durations": list(range(3, 16)),
            "resolutions": list(VIDEO_TOKENS), "audio": True, "audio_switch": False, "skus": {}}, *_openrouter()]
    if config.FAL_KEY:
        out.append({"id": config.FAL_MODEL, "provider": "fal", "name": "LTX-2.3 Fast (fal.ai)", "durations": [6, 8, 10],
                    "resolutions": list(config.FAL_PRICES), "audio": True, "audio_switch": True, "skus": {}})
    return [m for m in out if m["durations"] and m["resolutions"] and (m["audio"] or not audio)
            and any(rate(m, r, audio) for r in m["resolutions"])]


def model(model_id: str, audio: bool = False) -> dict:
    found = next((m for m in models(audio) if m["id"] == model_id), None)
    if not found:
        raise ValueError(f"The video model {model_id} cannot be used here. Choose another one.")
    return found


def missing_key(m: dict) -> str:
    """The name of the key this model still needs. Empty if it can be used (always in dry run)."""
    name = {"gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "fal": "FAL_KEY"}[m["provider"]]
    return "" if config.free_video() or getattr(config, name) else name


def rate(m: dict, resolution: str, audio: bool) -> tuple[float, float] | None:
    """(US dollars per second, US dollars per clip on top). None if the price is not known."""
    from .media import video_price
    if m["provider"] == "gemini":
        return video_price(1, resolution), 0.0
    if m["provider"] == "fal":
        return (config.FAL_PRICES[resolution], 0.0) if resolution in config.FAL_PRICES else None
    r, skus = resolution.lower(), m["skus"]
    sound = "with_audio" if audio or not any("without_audio" in k for k in skus) else "without_audio"

    def first(*names):
        return next((float(skus[n]) for n in names if n in skus), None)

    try:
        if "video_tokens" in skus:
            if resolution not in SIZES:
                return None
            w, h = SIZES[resolution]
            price = first(f"video_tokens_{r}", *([] if audio else ["video_tokens_without_audio"]), "video_tokens")
            return w * h * 24 / 1024 * price, 0.0
        if (cents := first(f"cents_per_video_output_second_{r}")) is not None:
            return cents / 100, (first("cents_per_image_input") or 0) / 100
        price = first(f"duration_seconds_{sound}_{r}", f"duration_seconds_{sound}", f"duration_seconds_{r}", "duration_seconds")
        return (price, 0.0) if price is not None else None
    except ValueError:
        return None


# ---- one clip ----
def resolution_for(m: dict, wanted: str) -> str:
    """The wanted resolution, or the next higher one the model has (else its highest)."""
    at = ORDER.index(wanted) if wanted in ORDER else ORDER.index("720p")
    return next((r for r in m["resolutions"] if ORDER.index(r) >= at), m["resolutions"][-1])


def quote(m: dict, needed: float, resolution: str, audio: bool = False) -> dict:
    """What a clip of at least `needed` seconds costs: the length is rounded up to one the model can make."""
    seconds = next((d for d in m["durations"] if d >= needed - 1e-6), m["durations"][-1])
    res = resolution_for(m, resolution)
    price = rate(m, res, audio)
    if price is None:
        raise ValueError(f"The price of {m['name']} in {res} is not known, so it is not used.")
    per_second, once = price
    cost = per_second * seconds + once
    short = seconds < needed - 1e-6
    return {"id": m["id"], "name": m["name"], "seconds": seconds, "resolution": res, "per_second": round(per_second, 5),
            "cost": round(cost, 5), "short": short, "missing_key": missing_key(m),
            "label": f"${cost:.2f} ({seconds} s paid) {m['name']}, {res}, ${per_second:.3f}/s" + (", too short for this clip" if short else "")
            + "".join(f" - {text}" for start, text in config.VIDEO_WARNINGS.items() if m["id"].startswith(start))}


def options(needed: float, resolution: str, audio: bool = False) -> list[dict]:
    """Every model with its price for this clip, cheapest first."""
    out = []
    for m in models(audio):
        try:
            out.append(quote(m, needed, resolution, audio))
        except ValueError:
            continue
    return sorted(out, key=lambda q: q["cost"])
