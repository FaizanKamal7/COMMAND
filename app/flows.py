"""Runs the bots. A bot only gets the Tools object, and Tools checks its permissions on every call."""
import asyncio
import hashlib
import logging
import secrets
import time
from pathlib import Path

from . import ai, bots, config, dryrun, media, prices, providers, timeline

log = logging.getLogger("flows")


class Blocked(Exception):
    """The bot stops on purpose because something is missing or not allowed."""


def video_settings(ws: "bots.Workspace") -> dict:
    """The one budget and schedule that all video styles of a workspace share."""
    return {"budget": config.VIDEO_MONTHLY_BUDGET_USD, **ws.store.settings("_video")}


def video_choice(ws: "bots.Workspace", slot: str) -> dict:
    """The model and resolution you chose on the Settings page. slot: single_take, or a cost mode of the story videos."""
    models = ws.store.settings("_models")
    saved = models.get(slot) or {}
    if slot == "video" and not saved:  # many clips: until you choose a model, your choice for "full" or a cheap one that can speak
        saved = models.get("full") or ({"model": config.CHEAP_VIDEO_MODEL} if config.OPENROUTER_API_KEY
                                       and any(m["id"] == config.CHEAP_VIDEO_MODEL for m in prices.models(True)) else {})
    return {"model": saved.get("model") or prices.default_id(), "resolution": saved.get("resolution") or config.CLIP_RESOLUTION}


class Tools:
    def __init__(self, workspace: "bots.Workspace", bot: dict, run_id: int):
        self._ws, self._bot, self._run = workspace, bot, run_id
        self.style = bot.get("style", "")
        self.run_id = run_id

    def _need(self, permission: str) -> None:
        if permission not in self._bot["allow"]:
            raise Blocked(f"{self._bot['name']} has no permission for: {bots.PERMISSIONS[permission]}.")

    async def ai(self, system: str, content: str, keys: tuple[str, ...], demo) -> dict:
        """demo is a function that returns the fixed text used while there is no API key."""
        self._need("ai")
        model = config.text_model()
        if not model:
            return demo()
        for _ in range(2):  # an answer in the wrong format is asked for once more
            self._budget(config.CALL_PRICES["idea"] if self.style else 0.0)
            answer, tokens_in, tokens_out = await ai.ask(system, content, keys)
            model = ai.used_model.get() or model
            self._ws.store.add_usage(self._run, self._bot["id"], model, tokens_in, tokens_out,
                                     config.cost(model, tokens_in, tokens_out), "idea" if self.style else "text", self.style)
            if answer is not None:
                return answer
            log.warning("run %s: %s did not answer in the expected format (%s tokens).", self._run, model, tokens_out)
        raise ValueError("The AI answer was not in the expected format, twice. Run it again.")

    async def ai_json(self, system: str, content: str, kind: str = "idea", scene: str = "") -> dict | None:
        """One call that returns a whole JSON object (any shape). None if the answer was not JSON. No demo here:
        the caller decides what happens without a key (config.text_model() is empty)."""
        self._need("ai")
        model = config.text_model()
        self._budget(config.CALL_PRICES["idea"])
        text, tokens_in, tokens_out = await ai.ask_text(system, content)
        model = ai.used_model.get() or model
        self._ws.store.add_usage(self._run, self._bot["id"], model, tokens_in, tokens_out, config.cost(model, tokens_in, tokens_out),
                                 kind, self.style, scene)
        return ai.parse_object(text)

    def _budget(self, price: float) -> None:
        budget, used = self._ws.settings(self._bot)["budget"], self._ws.store.stats(self._bot["id"])["cost"]
        if used >= budget or used + price > budget:
            raise Blocked(f"{self._bot['name']} has used ${used:.2f} of its ${budget:.2f} AI budget this month, so there is not "
                          "enough left for this step. Raise the limit on the Map or wait until next month.")
        if self.style:
            left = self.video_budget_left()
            if price > left or left <= 0:
                raise Blocked(f"The video budget has ${max(left, 0):.2f} left this month, and this step costs about ${price:.2f}. "
                              "Raise the video budget on the Experiments page, choose a cheaper cost mode, or wait until next month.")

    def video_budget_left(self) -> float:
        """Clips that were sent but not booked yet count too."""
        return video_settings(self._ws)["budget"] - self._ws.store.video_spent() - self._ws.store.video_pending()

    def video_choice(self, slot: str) -> dict:
        return video_choice(self._ws, slot)

    def video_settings(self) -> dict:
        return video_settings(self._ws)

    def run_cost(self) -> float:
        return self._ws.store.run_cost(self._run)

    # pictures and videos
    def can_spend(self, price: float) -> None:
        self._need("media")
        self._budget(price)

    def spent(self, model: str, price: float, kind: str = "", scene: str = "", tokens_in: int = 0, tokens_out: int = 0,
              estimated: bool = False) -> None:
        self._ws.store.add_usage(self._run, self._bot["id"], model, tokens_in, tokens_out, price, kind, self.style, scene, estimated)

    @staticmethod
    def _asked(image: Path, prompt: str, offer: dict, audio: bool) -> str:
        """A fingerprint of one clip request, to recognise a job that was already sent."""
        text = f"{offer['seconds']}|{offer['resolution']}|{audio}|{prompt}|"
        return hashlib.sha256(text.encode() + image.read_bytes()).hexdigest()

    def video_sent(self, image: Path, prompt: str, offer: dict, *, audio: bool = False, scene: str = "") -> bool:
        """True if exactly this clip was already sent and is still being made, so it costs nothing more."""
        return bool(self._ws.store.open_job(self._run, scene, offer["id"], self._asked(image, prompt, offer, audio)))

    async def video(self, image: Path, prompt: str, offer: dict, out: Path, *, audio: bool = False, scene: str = "",
                    kind: str = "clip", free: bool = False) -> dict:
        """Make one clip and write it to out. offer: a price from prices.quote(). Checks the budget first, books the real cost
        (or the estimate, if the service names none) and goes on with a job that was already sent.
        free: only a placeholder. Returns {"cost", "estimated", "took"} (took: seconds)."""
        self._need("media")
        begin, store = time.monotonic(), self._ws.store
        if free or config.free_video():
            await asyncio.to_thread(dryrun.silent_clip, image, out, offer["seconds"], audio)
            return {"cost": 0.0, "estimated": False, "took": round(time.monotonic() - begin, 1)}
        if offer["missing_key"]:
            raise Blocked(f"{offer['name']} needs the key {offer['missing_key']}. Add it on the Settings page or choose another model.")
        asked = self._asked(image, prompt, offer, audio)
        job, bill = store.open_job(self._run, scene, offer["id"], asked), {}
        if not job:
            self.can_spend(offer["cost"])
            job = {"key": secrets.token_hex(16), "ref": "", "booked": 0}
            store.add_job(job["key"], self._run, scene, offer["id"], asked, offer["cost"])

        def book(cost: float | None) -> None:
            bill.update(cost=offer["cost"] if cost is None else float(cost), estimated=cost is None)
            if not job["booked"]:  # a clip is booked once, even if it is downloaded in a second try
                job["booked"] = 1
                self.spent(offer["id"], bill["cost"], kind, scene, estimated=bill["estimated"])
                store.update_job(job["key"], booked=1)

        def note(ref: str = "", **price) -> None:
            if ref:
                store.update_job(job["key"], ref=ref)
            if "cost" in price:
                book(price["cost"])

        try:
            data, cost = await media.create_video(image, prompt, offer["seconds"], offer["resolution"], offer["id"], audio=audio,
                                                  job=job, note=note)
        except providers.Later:
            raise
        except Exception:
            store.update_job(job["key"], status="failed")
            raise
        if not bill:
            book(cost)
        out.write_bytes(data)
        store.update_job(job["key"], status="done")
        return {**bill, "took": round(time.monotonic() - begin, 1)}

    def new_file(self, kind: str) -> tuple[str, Path]:
        self._need("media")
        name = f"run{self._run}-{secrets.token_hex(4)}.{kind}"
        return name, self._ws.store.files / name

    def file(self, name: str) -> Path:
        self._need("media")
        return self._ws.store.files / Path(name).name

    def keep(self, name: str, kind: str, prompt: str, cost: float = 0.0, role: str = "") -> None:
        """Put a picture or video in the history, with the prompt that made it, so you can rate it later."""
        self._need("media")
        self._ws.store.add_media(name, self._run, self._bot["id"], kind, prompt, cost, self.style, role)

    def save_timeline(self, tl: dict, video: str) -> int:
        """Keep the timeline a finished video was made from, so it can be opened in the browser editor."""
        self._need("media")
        return timeline.save(self._ws.store.files / "videos" / str(self._run), tl, {"source": "app", "video": video})

    def lessons(self, role: str | None = None) -> dict[str, list[str]]:
        """What you taught this style through feedback, by area: story, picture, video. With a role (a scene such as
        engraving) only the lessons for that scene and the general ones; without, all of them, marked with their scene."""
        out: dict[str, list[str]] = {}
        for x in self._ws.store.lessons(self.style or "single_take"):
            if role is not None and x["role"] not in ("", role):
                continue
            out.setdefault(x["area"], []).append(f"[{x['role']}] {x['text']}" if x["role"] and role is None else x["text"])
        return out

    def liked(self, kind: str, role: str | None = None, limit: int = 3) -> list[str]:
        return self._ws.store.liked(kind, limit, self.style or "single_take", role)

    # video experiments and the cast library
    def save_video(self, **fields) -> None:
        self._ws.store.save_video(self._run, self.style, **fields)

    def videos(self) -> list[dict]:
        return self._ws.store.videos(self.style)

    def casts(self) -> list[dict]:
        self._need("profile")
        return self._ws.store.casts()

    def data_dir(self, name: str) -> Path:
        """A folder of this workspace for files such as the product catalog."""
        self._need("profile")
        path = self._ws.store.files / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def recent(self, key: str, limit: int = 30) -> list:
        """ctx[key] of this bot's latest runs, newest first, not counting this run."""
        return [r["ctx"][key] for r in self._ws.store.runs(limit=limit + 20)
                if r["bot"] == self._bot["id"] and r["id"] != self._run and r["ctx"].get(key)][:limit]

    # business information
    def profile(self) -> dict:
        self._need("profile")
        return self._ws.store.profile()

    def photos(self) -> list[Path]:
        """The photos you switched on for videos, at most three. Photos of different products would be mixed up."""
        self._need("profile")
        return [p for p in self._ws.store.photos() if p.name.startswith("main-")][:3]

    def earlier(self, key: str) -> list[str]:
        """What this bot made before, so it does not repeat itself."""
        return [r["ctx"][key] for r in self._ws.store.runs(limit=200) if r["bot"] == self._bot["id"] and r["ctx"].get(key)]

    def products(self) -> list[dict]:
        self._need("products")
        return self._ws.store.products()

    def product(self, sku: str) -> dict:
        self._need("products")
        p = self._ws.store.product(sku)
        if not p:
            raise Blocked("This product is not in the database.")
        return p

    def take_stock(self, sku: str) -> int:
        self._need("stock")
        return self._ws.store.take_stock(sku)

    def outbox(self, channel: str, title: str, body: str, file: str | None = None) -> None:
        self._need("outbox")
        self._ws.store.add_outbox(self._run, self._bot["id"], channel, title, body, file)

    def team(self) -> list[dict]:
        """The other bots of this workspace. There is no way to reach another workspace."""
        self._need("start")
        return [b for b in self._ws.bots() if b["id"] != self._bot["id"] and not self._ws.settings(b)["paused"]]

    def start(self, bot_id: str, text: str) -> int:
        self._need("start")
        bot = self._ws.bot(bot_id)
        return start(self._ws, bot, bot["from_text"](text, Tools(self._ws, bot, self._run)), parent=self._run)


_tasks: set[asyncio.Task] = set()


def start(ws: "bots.Workspace", bot: dict, inputs: dict, parent: int | None = None) -> int:
    settings = ws.settings(bot)
    if settings["paused"]:
        raise ValueError(f"{bot['name']} is paused.")
    run_id = ws.store.create_run(bot["id"], bot["title"](inputs, ws.store)[:70], inputs,
                                 {n["id"]: {"status": "idle"} for n in bot["nodes"]}, parent, settings["daily_runs"])
    spawn(ws, run_id)
    return run_id


def spawn(ws, run_id: int) -> None:
    task = asyncio.create_task(execute(ws, run_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def execute(ws, run_id: int) -> None:
    run = ws.store.run(run_id)
    bot, ctx, steps = ws.bot(run["bot"]), run["ctx"], run["steps"]
    tools = Tools(ws, bot, run_id)

    def save(status):
        ws.store.update_run(run_id, status, ctx, steps)

    for n in bot["nodes"]:
        nid = n["id"]
        if steps.get(nid, {}).get("status") in ("done", "skipped"):
            continue
        if nid in ctx.get("skip", []):
            steps[nid] = {"status": "skipped"}
            continue
        steps[nid] = {"status": "running"}
        save("running")
        try:
            await asyncio.sleep(config.STEP_DELAY)
            output = await bot["steps"][nid](ctx, tools)
        except Blocked as err:
            steps[nid] = {"status": "blocked", "output": {"Stopped": str(err)}}
            return save("blocked")
        except Exception as err:
            log.exception("run %s failed at %s", run_id, nid)
            detail = str(err) if type(err) is ValueError else f"{type(err).__name__}. See the window where the app runs."
            steps[nid] = {"status": "failed", "output": {"Error": detail}}
            return save("failed")
        if n["kind"] == "human":
            steps[nid] = {"status": "waiting", "output": output}
            return save("waiting")
        steps[nid] = {"status": "done", "output": output}
        save("running")
    save("done")


def why(run: dict) -> str:
    """The reason a run stopped or failed, for the list of runs. Empty for every other run."""
    if run["status"] not in ("blocked", "failed"):
        return ""
    out = next((s.get("output") or {} for s in run["steps"].values() if s.get("status") == run["status"]), {})
    return str(out.get("Stopped") or out.get("Error") or "")


def progress(run: dict, bot: dict | None) -> dict:
    """Where a run is, for the lists and the head of the run page: step 5 of 17, and the name of that step."""
    nodes = bot["nodes"] if bot else []
    states = [run["steps"].get(n["id"], {}).get("status", "idle") for n in nodes]
    at = next((i for i, s in enumerate(states) if s not in ("done", "skipped", "idle")), None)
    if at is None:  # between two steps, or finished
        at = next((i for i, s in enumerate(states) if s == "idle"), len(nodes) - 1)
    return {"at": at + 1, "total": len(nodes), "step": nodes[at]["label"] if nodes else ""}


def decide(ws, run_id: int, approve: bool, edits: dict[str, str], redo: bool = False) -> None:
    run = ws.store.run(run_id)
    if not run:
        raise LookupError("Run not found.")
    waiting = next((k for k, s in run["steps"].items() if s["status"] == "waiting"), None)
    if not waiting:
        raise ValueError("This run is not waiting for you.")
    if busy(ws, run_id):
        raise ValueError("Something in this step is still being made. Wait until it is finished.")
    asked = run["steps"][waiting]["output"]
    values = {f["key"]: edits.get(f["key"], f["value"]).strip() for f in asked["fields"]}
    if approve and any(not values[f["key"]] and not f.get("optional") for f in asked["fields"]):
        raise ValueError("Fill in every field before you approve.")
    for f in asked["fields"]:
        if approve and f.get("options") and values[f["key"]] not in f["options"]:
            raise ValueError(f"{f['label']}: choose one of the options.")
    check = ws.bot(run["bot"]).get("validate", {}).get(waiting)
    if approve and check and (problems := check(run["ctx"], values)):
        raise ValueError("Fix this first: " + " ".join(problems))
    if approve and asked.get("upload") and not run["ctx"].get(asked["upload"]):
        raise ValueError("Choose the video file first.")
    if redo and not asked.get("redo"):
        raise ValueError("This step cannot be repeated.")
    if not ws.store.claim(run_id):
        raise ValueError("This run was already decided.")
    if redo:
        # Your changes count for the new try, for example a changed picture prompt.
        run["ctx"]["edits"] = {**run["ctx"].get("edits", {}), **{k: v for k, v in values.items() if v}}
        order = list(run["steps"])
        for nid in order[order.index(asked["redo"]["step"]):order.index(waiting) + 1]:
            if run["steps"][nid]["status"] != "skipped":
                run["steps"][nid] = {"status": "idle"}
        ws.store.update_run(run_id, "running", run["ctx"], run["steps"])
        return spawn(ws, run_id)
    if not approve:
        run["steps"][waiting] = {"status": "rejected", "output": {"Result": "You rejected this"}}
        return ws.store.update_run(run_id, "rejected", run["ctx"], run["steps"])
    run["ctx"]["edits"] = {**run["ctx"].get("edits", {}), **values}
    run["steps"][waiting] = {"status": "done", "output": {"Result": "You approved this", **values}}
    ws.store.update_run(run_id, "running", run["ctx"], run["steps"])
    spawn(ws, run_id)


def retry(ws, run_id: int, changes: dict[str, str] | None = None) -> None:
    """Continue a stopped run at the step that stopped. Finished steps are kept, so you do not pay for them twice.
    changes: settings the bot allows you to change on the way, for example a cheaper cost mode."""
    run = ws.store.run(run_id)
    if not run:
        raise LookupError("Run not found.")
    settable = ws.bot(run["bot"]).get("retry_settable", {})
    for key, value in (changes or {}).items():
        if value not in settable.get(key, ()):
            raise ValueError(f"{key} cannot be set to {value} here.")
    if run["status"] not in ("failed", "blocked") or not ws.store.claim(run_id, run["status"]):
        raise ValueError("This run has not stopped.")
    run["ctx"].update(changes or {})
    for nid, step in run["steps"].items():
        if step["status"] in ("failed", "blocked", "running"):
            run["steps"][nid] = {"status": "idle"}
    ws.store.update_run(run_id, "running", run["ctx"], run["steps"])
    spawn(ws, run_id)


def attach(ws, run_id: int, name: str) -> None:
    """Add a file you made yourself to a waiting run."""
    run = ws.store.run(run_id)
    step = next((s for s in run["steps"].values() if s["status"] == "waiting"), None) if run else None
    if not step or not step["output"].get("upload"):
        raise ValueError("This run is not waiting for a file.")
    run["ctx"][step["output"]["upload"]] = name
    step["output"]["file"] = name
    ws.store.update_run(run_id, "waiting", run["ctx"], run["steps"])


# ---- board steps: a waiting step that shows several items (for example one picture per scene), each with its own
# buttons. An action changes ctx in the background; then the step is drawn again from ctx. One action per run at a
# time, so two clicks cannot overwrite each other.
_busy: dict[tuple[str, int], dict[str, str]] = {}
_locks: dict[tuple[str, int], asyncio.Lock] = {}


def busy(ws, run_id: int) -> dict[str, str]:
    """What is being made right now in this run: item id -> action."""
    return dict(_busy.get((ws.id, run_id), {}))


def act(ws, run_id: int, item: str, action: str, payload: dict) -> None:
    run = ws.store.run(run_id)
    if not run:
        raise LookupError("Run not found.")
    waiting = next((k for k, s in run["steps"].items() if s["status"] == "waiting"), None)
    if not waiting or "board" not in run["steps"][waiting]["output"]:
        raise ValueError("This run is not waiting for a choice on single items.")
    bot = ws.bot(run["bot"])
    fn = bot.get("actions", {}).get(action)
    allowed = {i["id"]: i.get("actions", []) for i in run["steps"][waiting]["output"]["board"]}
    if not fn or item not in allowed or action not in allowed[item]:
        raise ValueError("This action is not possible here.")
    key = (ws.id, run_id)
    if item in _busy.get(key, {}):
        raise ValueError("This is already being made. Wait a moment.")
    _busy.setdefault(key, {})[item] = action
    task = asyncio.create_task(_act(ws, bot, run_id, waiting, item, action, fn, payload))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _act(ws, bot, run_id, waiting, item, action, fn, payload) -> None:
    key = (ws.id, run_id)
    try:
        async with _locks.setdefault(key, asyncio.Lock()):
            run = ws.store.run(run_id)
            ctx, tools = run["ctx"], Tools(ws, bot, run_id)
            problems = ctx.setdefault("problems", {})
            problems.pop(item, None)
            try:
                await fn(ctx, tools, item, payload)
            except (Blocked, ValueError) as err:
                problems[item] = str(err)
            except Exception:
                log.exception("run %s: %s on %s failed", run_id, action, item)
                problems[item] = "Something went wrong. See the window where the app runs."
            output = await bot["steps"][waiting](ctx, tools)
            latest = ws.store.run(run_id)
            if latest["status"] != "waiting" or latest["steps"][waiting]["status"] != "waiting":
                return  # you decided in the meantime
            latest["steps"][waiting] = {"status": "waiting", "output": output}
            ws.store.update_run(run_id, "waiting", ctx, latest["steps"])
    finally:
        _busy.get(key, {}).pop(item, None)


async def repeat_forever() -> None:
    """Start bots that should work on their own every few days. Each run still waits for your approval.
    The first check is a minute after the start, so a restart never starts work at once."""
    await asyncio.sleep(60)
    while True:
        for ws in list(bots.ALL.values()):
            for bot in ws.bots():
                days = ws.settings(bot)["every_days"]
                if not bot.get("can_repeat") or not days or not ws.store.due(bot["id"], days):
                    continue
                try:
                    start(ws, bot, bot["from_text"]("", Tools(ws, bot, 0)))
                except (ValueError, Blocked) as err:
                    log.info("%s did not start on its own: %s", bot["id"], err)
        await asyncio.sleep(300)
