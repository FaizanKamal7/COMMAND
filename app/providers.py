"""OpenRouter and fal.ai: send a clip, wait for it, fetch it. media.create_video() chooses the service.

Both work with jobs. note() is called as soon as the job number is known and again when the price is known, so the caller can
store them: after a restart the same job is picked up again (job=...) and nothing is paid twice."""
import asyncio
import base64
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import config

OPENROUTER = "https://openrouter.ai/api/v1/videos"
FAL = "https://queue.fal.run"


class Refused(ValueError):
    """The service said no or the clip failed. This job is over; a new try is a new job."""


class Later(ValueError):
    """The clip may still be coming. Trying again picks up the same job."""


def _picture(image: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode()


def _reason(res: httpx.Response) -> str:
    try:
        data = res.json()
        error = data.get("error") or data.get("detail") or data
        text = error.get("message") if isinstance(error, dict) else error
        return str(text or res.reason_phrase)[:300]
    except (ValueError, AttributeError):
        return res.reason_phrase


async def _call(client: httpx.AsyncClient, service: str, method: str, url: str, **more) -> httpx.Response:
    try:
        return await client.request(method, url, **more)
    except httpx.HTTPError as err:
        raise Later(f"{service} could not be reached ({type(err).__name__}). Try again: a clip that was already sent is not "
                    "paid twice.") from err


async def _json(client, service: str, url: str) -> dict | None:
    """One look at a job. None: ask again in a moment."""
    try:
        res = await client.get(url)
    except httpx.HTTPError:
        return None
    if res.status_code in (408, 409, 425, 429) or res.status_code >= 500:
        return None
    if res.status_code in (401, 402, 403):
        raise Later(f"{service} answered with error {res.status_code}: {_reason(res)}")
    if res.status_code >= 400:
        raise Refused(f"{service} answered with error {res.status_code}: {_reason(res)}")
    try:
        return res.json()
    except ValueError:
        return None


async def _fetch(client, service: str, url: str) -> bytes:
    for _ in range(4):
        res = await _call(client, service, "GET", url)
        if res.status_code < 400 and res.content:
            return res.content
        if res.status_code == 410:
            raise Refused(f"{service} has already deleted this clip.")
        await asyncio.sleep(config.VIDEO_POLL)
    raise Later(f"The clip is ready at {service}, but it could not be downloaded. Try again; it is not paid twice.")


def _too_long(service: str) -> Later:
    return Later(f"{service} is still making this clip. Try again in a few minutes: the same clip is picked up and not paid twice.")


async def openrouter(image: Path, prompt: str, seconds: int, resolution: str, model: dict, audio: bool, job: dict, note) -> tuple[bytes, float | None]:
    """Returns the video and its real cost. job: {"key": your own number for this clip, "ref": OpenRouter's number, if known}."""
    headers, name = {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"}, "OpenRouter"
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20), headers=headers, follow_redirects=True) as client:
        ref = job.get("ref")
        if not ref:
            body = {"model": model["id"], "prompt": prompt, "duration": seconds, "resolution": resolution, "aspect_ratio": "9:16",
                    "frame_images": [{"type": "image_url", "image_url": {"url": _picture(image)}, "frame_type": "first_frame"}]}
            if model["audio_switch"]:
                body["generate_audio"] = audio
            res = await _call(client, name, "POST", OPENROUTER, json=body, headers={"Idempotency-Key": job["key"]})
            if res.status_code >= 500:  # it may have been accepted; the same Idempotency-Key finds it again
                raise Later(f"OpenRouter answered with error {res.status_code}: {_reason(res)}")
            if res.status_code >= 400:
                raise Refused(f"OpenRouter answered with error {res.status_code}: {_reason(res)}")
            try:
                ref = str(res.json()["id"])
            except (ValueError, KeyError, TypeError) as err:
                raise Later("OpenRouter gave an answer the app does not understand. Look at openrouter.ai/activity before you try again.") from err
            note(ref=ref)
        end = time.monotonic() + config.VIDEO_WAIT
        while time.monotonic() < end:
            data = await _json(client, name, f"{OPENROUTER}/{ref}")
            status, cost = (data or {}).get("status"), ((data or {}).get("usage") or {}).get("cost")
            if status == "completed":
                note(cost=cost)
                return await _fetch(client, name, f"{OPENROUTER}/{ref}/content?index=0"), cost
            if status in ("failed", "cancelled", "expired"):
                if cost:
                    note(cost=cost)
                error = data.get("error")
                error = error.get("message") if isinstance(error, dict) else error
                raise Refused(f"{model['name']} made no clip ({status}): {str(error or 'no reason given')[:300]}")
            await asyncio.sleep(config.VIDEO_POLL)
    raise _too_long(name)


async def fal(image: Path, prompt: str, seconds: int, resolution: str, model: dict, audio: bool, job: dict, note) -> tuple[bytes, float | None]:
    """fal does not report what a clip cost, so the cost is None and the estimate counts."""
    headers, name = {"Authorization": f"Key {config.FAL_KEY}"}, "fal.ai"
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20), headers=headers) as client:
        ref = job.get("ref")
        if not ref:
            body = {"image_url": _picture(image), "prompt": prompt, "duration": seconds, "resolution": resolution, "aspect_ratio": "9:16",
                    "generate_audio": audio}
            res = await _call(client, name, "POST", f"{FAL}/{model['id']}", json=body)
            if res.status_code >= 400:
                raise Refused(f"fal.ai answered with error {res.status_code}: {_reason(res)}")
            try:
                urls = {k: res.json()[f"{k}_url"] for k in ("status", "response")}
            except (ValueError, KeyError, TypeError) as err:
                raise Later("fal.ai gave an answer the app does not understand. Look at the fal.ai dashboard before you try again.") from err
            ref = json.dumps(urls)
            note(ref=ref)
        urls = json.loads(ref)
        if any(urlsplit(u)[:2] != ("https", "queue.fal.run") for u in urls.values()):
            raise Refused("fal.ai named an address this app does not send your key to.")
        end = time.monotonic() + config.VIDEO_WAIT
        while time.monotonic() < end:
            data = await _json(client, name, urls["status"])
            if (data or {}).get("status") == "COMPLETED":
                break
            await asyncio.sleep(config.VIDEO_POLL)
        else:
            raise _too_long(name)
        result = await _json(client, name, urls["response"])
        if result is None:
            raise Later("fal.ai did not hand over the clip. Try again; it is not paid twice.")
        link = (result.get("video") or {}).get("url") or ""
        if not link.startswith("https://"):
            raise Refused("fal.ai returned no video.")
        note(cost=None)
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:  # without your key: the link is public
        return await _fetch(client, name, link), None
