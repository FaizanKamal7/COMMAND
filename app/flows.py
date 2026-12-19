"""The flows you see on screen. Each node on the screen is one step function here."""
import asyncio
import html
import logging
import re

from . import ai, config, db

log = logging.getLogger("flows")


class Blocked(Exception):
    """The flow stops on purpose because something is missing or not allowed."""


def node(id, label, kind, col, row, text, **kw):
    return dict(id=id, label=label, kind=kind, col=col, row=row, text=text, **kw)


# kind: data (your database), ai (Claude), rule (plain Python check), human (you), out (result)
FLOWS = {
    "content": dict(
        name="Create an ad", summary="Turns one product into a listing, a TikTok caption and a video prompt.",
        inputs=[dict(key="sku", label="Product", type="product")],
        nodes=[
            node("product", "Load product", "data", 0, 1, "Reads the product record."),
            node("safety", "Safety papers", "rule", 1, 1, "Stops if safety documents or the maker's contact are missing."),
            node("listing", "Write listing", "ai", 2, 0, "Writes title, description and caption."),
            node("video", "Write video prompt", "ai", 2, 2, "Writes the prompt for your video tool."),
            node("check", "Fact check", "rule", 3, 1, "Compares numbers and claims with the product record."),
            node("approve", "Your approval", "human", 4, 1, "You edit, approve or reject."),
            node("tiktok", "TikTok draft", "out", 5, 0, "Puts the caption in the outbox."),
            node("vinted", "Vinted text", "out", 5, 1, "Puts the listing in the outbox. You post it by hand."),
            node("clip", "Video job", "out", 5, 2, "Puts the video prompt in the outbox."),
        ],
        edges=["product>safety", "safety>listing", "safety>video", "listing>check", "video>check",
               "check>approve", "approve>tiktok", "approve>vinted", "approve>clip"]),
    "message": dict(
        name="Answer a customer", summary="Finds the right product, drafts a reply and hands risky topics to you.",
        inputs=[dict(key="message", label="Customer message", type="text"),
                dict(key="channel", label="Channel", type="select", options=["TikTok Shop", "Vinted", "Alibaba"])],
        nodes=[
            node("inbox", "Message in", "data", 0, 1, "The message and where it came from."),
            node("match", "Find product", "data", 1, 1, "Looks for a product that fits the message."),
            node("classify", "What is it about?", "ai", 2, 1, "Sorts the message by topic."),
            node("draft", "Draft reply", "ai", 3, 0, "Writes a reply from the product facts."),
            node("check", "Fact check", "rule", 4, 0, "Compares numbers and claims with the product record."),
            node("approve", "Your approval", "human", 5, 0, "You edit, approve or reject."),
            node("handover", "You answer", "human", 4, 2, "Refunds, discounts, complaints and unclear messages."),
            node("reply", "Reply ready", "out", 6, 1, "Puts the reply in the outbox."),
        ],
        edges=["inbox>match", "match>classify", "classify>draft", "draft>check", "check>approve", "approve>reply",
               "classify>handover", "handover>reply"]),
    "order": dict(
        name="Engrave an order", summary="Checks the customer's text and shows a proof before anything is engraved.",
        inputs=[dict(key="sku", label="Product", type="product"),
                dict(key="engraving", label="Engraving text", type="text"),
                dict(key="customer", label="Order number", type="line")],
        nodes=[
            node("order", "Order in", "data", 0, 1, "Order number, product and text."),
            node("stock", "Stock check", "rule", 1, 1, "Stops if nothing is left."),
            node("text", "Text check", "rule", 2, 1, "Checks length, lines, symbols and brand names."),
            node("proof", "Draw proof", "rule", 3, 1, "Draws a layout preview of the text."),
            node("approve", "Your approval", "human", 4, 1, "You compare the proof with the order."),
            node("job", "Engraving job", "out", 5, 0, "Creates the job sheet and takes one unit from stock."),
            node("confirm", "Customer note", "out", 5, 2, "Writes the confirmation for the customer."),
        ],
        edges=["order>stock", "stock>text", "text>proof", "proof>approve", "approve>job", "approve>confirm"]),
}

CLAIMS = ["nickel-free", "nickel free", "nickelfrei", "waterproof", "wasserdicht", "hypoallergenic", "hypoallergen",
          "handmade", "handgemacht", "genuine leather", "echtleder", "vegan", "gold", "silver", "silber", "lifetime",
          "tarnish", "sustainable", "nachhaltig", "free shipping", "kostenloser versand", "refund", "discount", "rabatt"]
BRANDS = ["nike", "adidas", "rolex", "apple", "gucci", "disney", "cartier", "chanel", "louis vuitton", "bmw", "mercedes"]
HANDOVER = {"refund", "complaint", "discount", "order_status", "other"}


def warnings_for(text: str, p: dict) -> list[str]:
    out, low = [], text.lower()
    allowed = " ".join(str(v) for v in ai.facts(p).values()).lower()
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", allowed.replace(",", "."))}
    for n in re.findall(r"\d+(?:[.,]\d+)?", text):
        if float(n.replace(",", ".")) not in numbers:
            out.append(f"The number {n} is not in the product record.")
    out += [f'The claim "{c}" is not in the product record.' for c in CLAIMS
            if re.search(rf"\b{re.escape(c)}\b", low) and c not in allowed]
    return list(dict.fromkeys(out))


def need_product(ctx):
    p = db.product(ctx["sku"])
    if not p:
        raise Blocked("This product is not in the database.")
    return p


# ---- steps: each returns what the screen shows, and may set ctx values or skip nodes ----
async def load_product(ctx):
    p = need_product(ctx)
    return {"Product": p["name"], "Price": f"€{p['price']:.2f}", "Stock": p["stock"], "Material": p["material"]}


async def safety(ctx):
    p = need_product(ctx)
    missing = [label for key, label in (("safety_docs", "safety documents (for example a nickel or chromium VI test report)"),
                                        ("manufacturer_contact", "manufacturer name and contact"),
                                        ("material", "material")) if not str(p.get(key, "")).strip()]
    if missing:
        raise Blocked("Missing: " + "; ".join(missing) + ". Ask the supplier, add it under Products, then run again.")
    return {"Documents": p["safety_docs"], "Manufacturer": p["manufacturer_contact"]}


async def write_listing(ctx):
    ctx["listing"] = await ai.run("listing", need_product(ctx))
    return ctx["listing"]


async def write_video(ctx):
    ctx["video"] = await ai.run("video", need_product(ctx))
    return ctx["video"]


async def check_content(ctx):
    ctx["warnings"] = warnings_for(" ".join(ctx["listing"].values()) + " " + ctx["video"]["hook"], need_product(ctx))
    return {"Result": "Needs a closer look" if ctx["warnings"] else "No problems found", "Warnings": ctx["warnings"]}


async def ask_content(ctx):
    l, v = ctx["listing"], ctx["video"]
    return {"fields": [dict(key="title", label="Title", value=l["title"]),
                       dict(key="description", label="Description", value=l["description"], long=True),
                       dict(key="caption", label="TikTok caption", value=l["caption"], long=True),
                       dict(key="prompt", label="Video prompt", value=v["prompt"], long=True)],
            "warnings": ctx["warnings"]}


def outbox(channel, title, body):
    async def step(ctx):
        e = ctx.get("edits", {})
        db.add_outbox(ctx["run_id"], channel, title(ctx), body(ctx, e))
        return {"Result": "In the outbox", "Channel": channel}
    return step


async def message_in(ctx):
    return {"Channel": ctx["channel"], "Message": ctx["message"]}


async def match(ctx):
    low = ctx["message"].lower()
    hits = [p for p in db.products()
            if any(k.strip() and re.search(rf"\b{re.escape(k.strip().lower())}", low) for k in p["keywords"].split(","))]
    if len(hits) == 1:
        ctx["sku"] = hits[0]["sku"]
        return {"Product": hits[0]["name"]}
    return {"Product": "More than one fits" if hits else "None found", "Matches": [p["name"] for p in hits]}


async def classify(ctx):
    cat = (await ai.run("classify", None, ctx["message"]))["category"].lower()
    ctx["category"] = cat
    if cat in HANDOVER or not ctx.get("sku") or cat not in {c for c, _ in ai.WORDS}:
        ctx["skip"] = ["draft", "check", "approve"]
        ctx["why"] = (f"Topic: {cat.replace('_', ' ')}. These always go to you." if cat in HANDOVER
                      else "The message does not point to exactly one product.")
        return {"Topic": cat, "Next": "You answer"}
    ctx["skip"] = ["handover"]
    return {"Topic": cat, "Next": "The AI drafts a reply"}


async def draft(ctx):
    ctx["draft"] = (await ai.run("reply", need_product(ctx), ctx["message"]))["reply"]
    return {"Reply": ctx["draft"]}


async def check_reply(ctx):
    ctx["warnings"] = warnings_for(ctx["draft"], need_product(ctx))
    return {"Result": "Needs a closer look" if ctx["warnings"] else "No problems found", "Warnings": ctx["warnings"]}


async def ask_reply(ctx):
    return {"context": ctx["message"], "fields": [dict(key="reply", label="Reply", value=ctx["draft"], long=True)],
            "warnings": ctx["warnings"]}


async def ask_handover(ctx):
    return {"context": ctx["message"], "fields": [dict(key="reply", label="Your reply", value="", long=True)],
            "warnings": [ctx["why"]]}


async def order_in(ctx):
    return {"Order": ctx["customer"], "Product": need_product(ctx)["name"], "Text": ctx["engraving"]}


async def stock(ctx):
    p = need_product(ctx)
    if p["stock"] < 1:
        raise Blocked(f"{p['name']} is out of stock.")
    return {"In stock": p["stock"]}


async def text_check(ctx):
    p, lines = need_product(ctx), ctx["engraving"].strip().splitlines()
    if len(lines) > p["max_lines"]:
        raise Blocked(f"The text has {len(lines)} lines. This product has room for {p['max_lines']}.")
    for line in lines:
        if len(line.strip()) > p["max_chars"]:
            raise Blocked(f'"{line.strip()}" has {len(line.strip())} characters. The limit is {p["max_chars"]} per line.')
    bad = sorted({c for c in "".join(lines) if not (c.isalpha() or c.isdigit() or c in " .,-&+'’!?/:♥")})
    if bad:
        raise Blocked("These symbols may not engrave cleanly: " + " ".join(bad))
    low = ctx["engraving"].lower()
    ctx["warnings"] = [f'"{b}" may be a protected brand name.' for b in BRANDS if re.search(rf"\b{re.escape(b)}\b", low)]
    return {"Lines": len(lines), "Longest line": max(len(x.strip()) for x in lines), "Warnings": ctx["warnings"]}


async def proof(ctx):
    lines = [x.strip() for x in ctx["engraving"].strip().splitlines()]
    size = min(40, int(520 / max(len(x) for x in lines)))
    y0 = 90 - (len(lines) - 1) * size * 0.6 + size * 0.35
    texts = "".join(f'<text x="200" y="{y0 + i * size * 1.2:.0f}" font-size="{size}" text-anchor="middle" '
                    f'font-family="Georgia,serif" fill="#2a1a12">{html.escape(x)}</text>' for i, x in enumerate(lines))
    ctx["svg"] = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 180"><rect x="10" y="30" width="380" '
                  f'height="120" rx="14" fill="#c9a27c" stroke="#7d5636" stroke-width="3"/>{texts}</svg>')
    return {"Result": "Proof drawn", "svg": ctx["svg"]}


async def ask_proof(ctx):
    return {"context": f"Order {ctx['customer']}: {ctx['engraving']}", "svg": ctx["svg"], "fields": [],
            "warnings": ctx["warnings"]}


async def make_job(ctx):
    p, left = need_product(ctx), db.take_stock(ctx["sku"])
    db.add_outbox(ctx["run_id"], "Workshop", f"Engrave order {ctx['customer']}",
                  f"Product: {p['name']} ({p['sku']})\nText exactly as written:\n{ctx['engraving'].strip()}")
    return {"Result": "Job created", "Stock left": left}


async def confirm(ctx):
    p = need_product(ctx)
    db.add_outbox(ctx["run_id"], "Customer", f"Confirm order {ctx['customer']}",
                  f"Hi, thank you for your order! We will engrave this text on your {p['name'].split()[-1].lower()}:\n\n"
                  f"{ctx['engraving'].strip()}\n\nPlease tell us today if anything should change.")
    return {"Result": "In the outbox"}


STEPS = {
    "content": dict(product=load_product, safety=safety, listing=write_listing, video=write_video, check=check_content,
                    approve=ask_content,
                    tiktok=outbox("TikTok", lambda c: "TikTok caption", lambda c, e: e["caption"]),
                    vinted=outbox("Vinted (post by hand)", lambda c: e_title(c), lambda c, e: e["description"]),
                    clip=outbox("Video tool", lambda c: "Video prompt", lambda c, e: e["prompt"])),
    "message": dict(inbox=message_in, match=match, classify=classify, draft=draft, check=check_reply, approve=ask_reply,
                    handover=ask_handover,
                    reply=outbox("Customer", lambda c: f"Reply on {c['channel']}", lambda c, e: e["reply"])),
    "order": dict(order=order_in, stock=stock, text=text_check, proof=proof, approve=ask_proof, job=make_job,
                  confirm=confirm),
}


def e_title(ctx):
    return ctx["edits"]["title"]


# ---- engine ----
_tasks: set[asyncio.Task] = set()


def start(flow: str, inputs: dict) -> int:
    title = {"content": lambda: (db.product(inputs["sku"]) or {}).get("name", "?"),
             "message": lambda: inputs["message"][:60], "order": lambda: f"Order {inputs['customer']}"}[flow]()
    run_id = db.create_run(flow, title, inputs, {n["id"]: {"status": "idle"} for n in FLOWS[flow]["nodes"]})
    spawn(run_id)
    return run_id


def spawn(run_id: int) -> None:
    task = asyncio.create_task(execute(run_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def execute(run_id: int) -> None:
    run = db.get_run(run_id)
    flow, ctx, steps = run["flow"], {**run["ctx"], "run_id": run_id}, run["steps"]
    for n in FLOWS[flow]["nodes"]:
        nid = n["id"]
        if steps[nid]["status"] in ("done", "skipped"):
            continue
        if nid in ctx.get("skip", []):
            steps[nid] = {"status": "skipped"}
            continue
        steps[nid] = {"status": "running"}
        db.update_run(run_id, "running", ctx, steps)
        try:
            await asyncio.sleep(config.STEP_DELAY)
            output = await STEPS[flow][nid](ctx)
        except Blocked as err:
            steps[nid] = {"status": "blocked", "output": {"Stopped": str(err)}}
            return db.update_run(run_id, "blocked", ctx, steps)
        except Exception as err:
            log.exception("run %s failed at %s", run_id, nid)
            detail = str(err) if isinstance(err, ValueError) else f"{type(err).__name__}. See the server log."
            steps[nid] = {"status": "failed", "output": {"Error": detail}}
            return db.update_run(run_id, "failed", ctx, steps)
        if n["kind"] == "human":
            steps[nid] = {"status": "waiting", "output": output}
            return db.update_run(run_id, "waiting", ctx, steps)
        steps[nid] = {"status": "done", "output": output}
        db.update_run(run_id, "running", ctx, steps)
    db.update_run(run_id, "done", ctx, steps)


def decide(run_id: int, approve: bool, edits: dict[str, str]) -> None:
    run = db.get_run(run_id)
    if not run:
        raise LookupError("Run not found.")
    waiting = next((k for k, s in run["steps"].items() if s["status"] == "waiting"), None)
    if not waiting:
        raise ValueError("This run is not waiting for you.")
    step = run["steps"][waiting]
    values = {f["key"]: edits.get(f["key"], f["value"]).strip() for f in step["output"]["fields"]}
    if approve and any(not v for v in values.values()):
        raise ValueError("Fill in every field before you approve.")
    if not db.claim_waiting(run_id):
        raise ValueError("This run was already decided.")
    if not approve:
        run["steps"][waiting] = {"status": "rejected", "output": {"Result": "You rejected this"}}
        return db.update_run(run_id, "rejected", run["ctx"], run["steps"])
    run["ctx"]["edits"] = values
    run["steps"][waiting] = {"status": "done", "output": {"Result": "You approved this", **values}}
    db.update_run(run_id, "running", run["ctx"], run["steps"])
    spawn(run_id)
