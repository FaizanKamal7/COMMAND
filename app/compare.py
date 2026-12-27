"""Compare models: one picture and one motion text, made into a clip by two or three models at the same time."""
import asyncio
import secrets

from . import config, flows, prices

START = secrets.token_hex(8)  # a new one at every start of the app: a clip "running" since another start was interrupted
_running: set[tuple[str, int, int]] = set()


def listing(ws) -> list[dict]:
    out = ws.store.comparisons()
    for c in out:
        for r in c["results"]:
            if r["status"] == "running" and r["start"] != START:
                r.update(status="failed", error="Interrupted. Try again picks up the clip if it was already sent.")
    return out


def start(ws, tools, ask: dict) -> int:
    if len(set(ask["models"])) != len(ask["models"]):
        raise ValueError("Choose two or three different models.")
    if not (ws.store.files / ask["picture"]).is_file():
        raise ValueError("Add a picture first.")
    if ask["resolution"] not in prices.ORDER:
        raise ValueError("Unknown resolution.")
    offers = [prices.quote(prices.model(m, ask["audio"]), ask["seconds"], ask["resolution"], ask["audio"]) for m in ask["models"]]
    if missing := {o["missing_key"] for o in offers if o["missing_key"]}:
        raise ValueError(f"Add {' and '.join(sorted(missing))} on the Settings page first.")
    total = sum(o["cost"] for o in offers)
    if total > ask["shown_cost"] + 0.005:
        raise ValueError(f"The price has changed: this now costs ${total:.2f}. Look at the prices again, then start.")
    if not config.free_video():
        tools.can_spend(total)  # all of them must fit in the budget, not only the first one
    cid = ws.store.add_comparison({k: ask[k] for k in ("picture", "prompt", "seconds", "resolution", "audio")} | {
        "results": [{"offer": o, "status": "running", "start": START} for o in offers]})
    for i in range(len(offers)):
        _spawn(ws, tools, cid, i)
    return cid


def retry(ws, tools, cid: int, index: int) -> None:
    c = ws.store.comparison(cid)
    if not c or not 0 <= index < len(c["results"]):
        raise LookupError("Comparison not found.")
    if c["results"][index]["status"] == "done" or (ws.id, cid, index) in _running:
        raise ValueError("This clip is finished or still being made.")
    ws.store.update_result(cid, index, status="running", start=START, error="")
    _spawn(ws, tools, cid, index)


def _spawn(ws, tools, cid: int, index: int) -> None:
    key = (ws.id, cid, index)
    _running.add(key)
    task = asyncio.create_task(_make(ws, tools, cid, index))
    flows._tasks.add(task)
    task.add_done_callback(lambda t: (flows._tasks.discard(t), _running.discard(key)))


async def _make(ws, tools, cid: int, index: int) -> None:
    c = ws.store.comparison(cid)
    offer = c["results"][index]["offer"]
    try:
        name, out = tools.new_file("mp4")
        made = await tools.video(tools.file(c["picture"]), c["prompt"], offer, out, audio=c["audio"], scene=f"compare{cid}.{index}", kind="compare")
        tools.keep(name, "clip", c["prompt"], made["cost"], "compare")
        ws.store.update_result(cid, index, status="done", file=name, **made)
    except (ValueError, flows.Blocked) as err:
        ws.store.update_result(cid, index, status="failed", error=str(err))
    except Exception:
        flows.log.exception("comparison %s, result %s failed", cid, index)
        ws.store.update_result(cid, index, status="failed", error="Something went wrong. See the window where the app runs.")
