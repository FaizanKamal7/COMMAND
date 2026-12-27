"""One real, free test of Lyria through OpenRouter. Run from the project folder:

    .venv\\Scripts\\python tools\\test_lyria.py

Sends one request to the free model, with a price limit of $0, and saves the track in the music library of the workspace
"engraving" as "not kept". Keys are never printed."""
import asyncio
import re
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, keys, music, music_providers as mp  # noqa: E402


def load_key() -> str:
    keys.apply()
    if config.OPENROUTER_API_KEY:
        return "saved key"
    if keys.path().exists():  # typed into the file by hand, not encrypted: used in memory only
        for line in keys.path().read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "OPENROUTER_API_KEY" and value.strip().strip("\"'").startswith("sk-or-"):
                config.OPENROUTER_API_KEY = value.strip().strip("\"'")
                return "plain text in keys.env"
    return "CLAUDE_API_KEY" if mp.openrouter_key() else ""


def account() -> dict:
    res = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {mp.openrouter_key()}"}, timeout=20)
    data = res.json().get("data", {}) if res.status_code == 200 else {}
    return {"status": res.status_code, **{k: data.get(k) for k in ("usage", "is_free_tier", "free_model_daily_requests")}}


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if not (source := load_key()):
        sys.exit("There is no OpenRouter key. Nothing was sent.")
    config.DRY_RUN = False
    print("Key from:", source, "| account before:", account())
    begin = time.monotonic()
    try:
        made = await mp.generate("openrouter-lyria-free", "warm", 90)
    except mp.Failed as err:
        text = re.sub(r"sk-or-\S+", "[key]", str(err))
        print(f"NO TRACK. Status {err.status}. {text}\nRate limit headers: {err.limits or 'none'}\nAccount after: {account()}")
        return
    print(f"MADE in {time.monotonic() - begin:.0f} s: {len(made['data'])} bytes, first bytes {made['data'][:12]!r}, cost ${made['cost']}")
    track = music.add(config.DATA / "files" / "engraving", mood="warm", bpm=90, **made)
    print("Format:", track["original"], "| seconds:", track["seconds"], "| saved as", track["file"], "| account after:", account())


if __name__ == "__main__":
    asyncio.run(main())
