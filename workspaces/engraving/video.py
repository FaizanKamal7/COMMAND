"""The video bot: business information > idea > two pictures > video > text on screen. You approve before money is spent.

One picture shows the product from its best-known side (it opens the video), the other shows the engraving (it becomes the clip).
Two simple pictures, because one picture with both sides made the picture model draw impossible products."""
import asyncio
import random
import re
from pathlib import Path

from app import ai, config, media, prices, timeline, vision
from app.bots import node
from app.flows import Blocked

from . import compliance
from .ideas import IDEAS, THEMES

AUTO, PHOTO = "Automatic AI video", "Moving photo"
PICTURES_COST = 2 * (media.IMAGE_PRICE + config.CALL_PRICES["vision"])
# The clip is as long as the spoken line plus half a second. The narrator speaks slowly: about 14 letters a second, so the
# 16 words the idea may have take about 8 seconds. Without a spoken line the clip is 8 seconds.
LETTERS_PER_SECOND, SPARE, SHORTEST, SILENT = 14, 0.5, 4.0, 8.0
TRIES = 3  # the first try and at most two automatic retries
KEYS = ("title", "engraving", "front_prompt", "image_prompt", "motion", "voiceover", "lines", "caption")

# The instructions live in the style folder, so every style keeps its prompt in the same place.
SYSTEM = (Path(__file__).parent / "styles" / "single_take" / "idea_prompt.md").read_text(encoding="utf-8")

SOUND = ("Sound: only quiet natural sounds of this room and the narrator. No music, no traffic, no trains, no birds, no other voices. "
         "Nobody in the picture speaks. No subtitles or other text appear in the video.")


def language(info: dict) -> str:
    return (info.get("language") or "Deutsch").strip()


def rule(lang: str) -> str:
    """Appended to the instructions, so every viewer-facing text is in one language."""
    return (f" Write engraving, voiceover, lines, caption and hashtags strictly in {lang}: no English words or English hashtags, "
            f"natural everyday {lang} as a native speaker writes it. Only front_prompt, image_prompt and motion are in English, because the "
            "picture and video models follow English best.")


def taught(lessons: dict[str, list[str]], *areas: str) -> str:
    """Your lessons as instructions. They come from you, so they are rules, not information."""
    rows = [f"- ({a}) {x}" for a in areas for x in lessons.get(a, [])]
    return ("\nLessons from the owner's feedback on earlier videos. Follow every one; they win over the rules above:\n"
            + "\n".join(rows)) if rows else ""


def video_prompt(ctx: dict, lang: str, lessons: dict[str, list[str]] | None = None) -> str:
    """The motion text, the spoken words in the right language, the sound rules and your video lessons."""
    words = (ctx["edits"].get("voiceover") or "").strip()
    spoken = (f' A calm, warm off-screen narrator speaks in {lang}, clearly and slowly, exactly these words: "{words}".'
              if words else "")
    extra = " ".join((lessons or {}).get("video", []))
    return f"{ctx['edits']['motion']}{spoken} {SOUND}" + (f" Also: {extra}" if extra else "")


def needed(voiceover: str) -> float:
    """Seconds of clip for this spoken line. At least 4, so the text on screen can be read; the finished video may have 15 in all."""
    words = voiceover.strip()
    return min(max(len(words) / LETTERS_PER_SECOND + SPARE, SHORTEST), 15 - media.INTRO) if words else SILENT


def menu(ctx, t) -> dict:
    """The dropdown with the video models, each with its price for this clip. Only models that make sound: the narrator is
    spoken by the video model."""
    choice = t.video_choice("single_take")
    offers = prices.options(needed(ctx["edits"].get("voiceover", "")), choice["resolution"], audio=True)
    value = ctx["edits"].get("video_model") or choice["model"]
    return dict(key="video_model", label="Video model, with the price of this clip", value=value, options=[o["id"] for o in offers],
                labels={o["id"]: o["label"] + (f" - needs {o['missing_key']}" if o["missing_key"] else "") for o in offers})


def offer(ctx, t, model: str = "") -> dict:
    choice = t.video_choice("single_take")
    m = prices.model(model or ctx["edits"].get("video_model") or choice["model"], audio=True)
    return prices.quote(m, needed(ctx["edits"].get("voiceover", "")), choice["resolution"], audio=True)


def estimate(t, mode: str = "auto") -> float:
    """A whole video before the idea is written: a line of about 7.5 seconds."""
    if mode != "auto":
        return PICTURES_COST if mode == "photo" else 0.0
    choice = t.video_choice("single_take")
    return round(PICTURES_COST + prices.quote(prices.model(choice["model"], audio=True), 7.5, choice["resolution"], audio=True)["cost"], 4)


async def brief(ctx, t):
    info, photos = t.profile(), t.photos()
    missing = [label for key, label in (("name", "business name"), ("offer", "what you sell")) if not info.get(key, "").strip()]
    if missing:
        raise Blocked("Fill in on the Business page: " + ", ".join(missing) + ".")
    if ctx["how"] not in (AUTO, PHOTO):  # an old run that asked for the removed Google Flow way
        ctx["how"] = AUTO if config.live_media() else PHOTO
    warn = [] if photos else ["No product photo is switched on for videos, so the strap in the video will not look like yours. See the Business page."]
    ctx["photo_note"] = warn
    return {"Business": info["name"], "Product photos": len(photos), "Method": ctx["how"], "Warnings": warn}


async def idea(ctx, t):
    product, used = t.product(ctx["sku"]), t.earlier("title")

    def from_library():
        fits = [i for i in IDEAS if ctx["theme"] in ("Surprise me", i["theme"])] or IDEAS
        return random.choice([i for i in fits if i["title"] not in used] or fits)

    facts = {k: product[k] for k in ("name", "material", "description", "max_chars")}
    liked = {"pictures you liked": t.liked("picture"), "videos you liked": t.liked("clip")}
    good = ai.outside(str(liked), "examples_the_owner_liked") if any(liked.values()) else ""
    content = "\n".join(filter(None, [ai.outside(str(t.profile()), "business"), ai.outside(str(facts), "product"),
                                      ai.outside(str(used[:40]), "already_used_titles"), good,
                                      f"Theme: {ctx['theme']}", ai.outside(ctx.get("wish") or "none", "special_wish"),
                                      "Write one new idea."]))
    system = SYSTEM + rule(language(t.profile())) + taught(t.lessons(), "story", "picture", "video")
    made = await t.ai(system, content, KEYS, from_library)
    made.setdefault("voiceover", "")
    made.setdefault("front_prompt", "")
    ctx.pop("pictures", None)
    ctx.update({k: made[k] for k in KEYS})
    return {k.replace("_", " "): made[k] for k in KEYS}


async def ok_idea(ctx, t):
    cost = f"about ${PICTURES_COST:.2f}"
    if ctx["how"] == AUTO:
        cost += f"; the whole video about ${estimate(t):.2f}. You choose the video model after the pictures"
    if not config.live_media():
        cost = "nothing. Without a Google key you get an example picture, not an AI video"
    limit = t.product(ctx["sku"])["max_chars"]
    warn = [*ctx["photo_note"]]
    if len(ctx["engraving"]) > limit:
        warn.append(f"The engraving is longer than the {limit} characters that fit on this product.")
    return {"context": f"The next step costs {cost}.", "warnings": warn, "redo": {"step": "idea", "label": "Another idea"},
            "fields": [dict(key="title", label="Title", value=ctx["title"]),
                       dict(key="lines", label="Text on screen, one line per row", value=ctx["lines"], long=True),
                       dict(key="front_prompt", label="Picture 1: the product from its best-known side (empty = leave out)",
                            value=ctx.get("front_prompt", ""), long=True, optional=True),
                       dict(key="image_prompt", label="Picture 2: the engraving", value=ctx["image_prompt"], long=True),
                       dict(key="motion", label="Movement and sound", value=ctx["motion"], long=True),
                       dict(key="voiceover", label="Voiceover, spoken in the video (empty = no voice)",
                            value=ctx.get("voiceover", ""), long=True, optional=True),
                       dict(key="caption", label="TikTok caption", value=ctx["caption"], long=True)]}


CHECK = ("You inspect an AI-made photo for mistakes before a shop publishes it. The product: {facts}. First list, in \"parts\", every piece of "
         "the product you see and what each piece is joined to; look closely at both ends of every piece. Then judge strictly whether a "
         "real product could look like this. {rule} An impossible product has an extra, missing or loose piece, two pieces joined to the "
         "same side, a piece that changes from its outer to its inner side without a visible fold, a piece that ends in nothing or passes "
         "through something, or a stiff, twisted or floating shape. Also check the hands: five fingers, joined to a person. Answer JSON "
         '{{"parts": "text", "text": "all lettering on the product except the face of a watch, exactly as written, or empty", '
         '"possible": true or false, "hands_ok": true or false, "problem": "at most 15 words, or empty"}}.')
STRAP = ("A watch has exactly two strap pieces on opposite sides of the case: a short one with the buckle and a long one with holes. "
         "Count the strap ends: there are exactly two, one buckle and one tip.")
FRONT = ("The first reference image shows the same person, place, light and product from another side. Keep the person, the clothes, the "
         "room and the look of the product, but use the new pose described here and show no engraving. ")


async def check(ctx, t, kind: str, picture: Path) -> tuple[list, str]:
    """Looks at one picture. Returns (badges, reason to make it again or empty)."""
    product = t.product(ctx["sku"])
    facts = f"{product['name']}. {product['description']} {product['material']}"
    rule = STRAP if "strap" in facts.lower() else ""
    try:
        t.can_spend(config.CALL_PRICES["vision"])
        a, cost, tokens_in, tokens_out = await vision.ask(CHECK.format(facts=facts, rule=rule), [picture])
    except (Blocked, ValueError) as err:
        return [["warn", f"Not checked: {err}"[:160]]], ""
    t.spent(config.VISION_MODEL, cost, "vision", kind, tokens_in, tokens_out)
    if not a or "possible" not in a:
        return [["warn", "Not checked: the check gave no readable answer"]], ""
    bad = []
    if not a["possible"] or a.get("hands_ok") is False:
        bad.append(str(a.get("problem") or "The product or a hand looks impossible")[:160])
    if kind == "engraving":
        read, want = (compliance.norm(str(x)).replace(" ", "") for x in (a.get("text", ""), wanted(ctx)))
        if read != want:
            bad.append(f'Engraving reads "{a.get("text", "")}"'[:160])
    return ([["bad", x] for x in bad] or [["ok", "Shape and text look right"]]), " ".join(bad)


def wanted(ctx) -> str:
    """The engraving. If you changed the text in quotes in the picture prompt, that text counts."""
    prompt = picture_prompt(ctx, "engraving")
    if ctx["engraving"] in prompt:
        return ctx["engraving"]
    quoted = re.findall(r'["\u201c\u201e]([^"\u201c\u201d]+)["\u201c\u201d]', prompt)
    return quoted[-1] if quoted else ctx["engraving"]


def picture_prompt(ctx, kind: str) -> str:
    own = ctx.get("pictures", {}).get(kind, {}).get("prompt")
    return own or ctx["edits"].get("image_prompt" if kind == "engraving" else "front_prompt", "")


async def make_picture(ctx, t, kind: str) -> None:
    prompt, live = picture_prompt(ctx, kind), config.live_media()
    refs, full = t.photos(), prompt
    if kind == "front":
        refs, full = [t.file(ctx["image"]), *refs], FRONT + prompt
    made = None
    for attempt in range(TRIES):
        name, out = t.new_file("jpg")
        if live:
            try:
                t.can_spend(media.IMAGE_PRICE)
            except Blocked:
                if made:
                    break  # keep the picture there is, with its warning
                raise
            data = await media.create_image(full, refs)
            t.spent(config.IMAGE_MODEL, media.IMAGE_PRICE, "image", kind)
            await asyncio.to_thread(media.clean_photo, data, out)
            t.keep(name, "picture", prompt, media.IMAGE_PRICE)
            badges, again = await check(ctx, t, kind, out)
        else:
            await asyncio.to_thread(media.placeholder, ctx["engraving"], next(iter(t.photos()), None), out)
            badges, again = [], ""
        made = {"file": name, "badges": badges, "attempts": attempt + 1, "prompt": prompt}
        if not again:
            break
    ctx.setdefault("pictures", {})[kind] = made
    if kind == "engraving":
        ctx["image"] = made["file"]


async def image(ctx, t):
    for kind in ("engraving", "front"):
        if picture_prompt(ctx, kind) and not ctx.get("pictures", {}).get(kind):
            await make_picture(ctx, t, kind)
    made = ctx["pictures"]
    return {"Result": f"{len(made)} picture(s) created", "Tries": sum(p["attempts"] for p in made.values()), "file": ctx["image"]}


LABELS = {"front": "opens the video (2 s)", "engraving": "becomes the video clip"}


async def ok_image(ctx, t):
    paid = ctx["how"] == AUTO and config.live_media()
    cost = "the price next to the video model below" if paid else "nothing"
    board = [{"id": kind, "role": LABELS[kind], "kind": "picture", "file": p["file"], "prompt": p["prompt"], "badges": p["badges"],
              "attempts": p["attempts"], "problem": ctx.get("problems", {}).get(kind), "actions": ["regenerate"]}
             for kind in LABELS if (p := ctx["pictures"].get(kind))]
    warn = [f"The {k} picture still has a problem after {p['attempts']} tries. Look closely or make it again."
            for k, p in ctx["pictures"].items() if any(b[0] == "bad" for b in p["badges"])]
    return {"context": f"Check the product, the hands and the spelling of the engraving. The automatic check can miss mistakes. Not right? "
                       f"Change the prompt if needed and press Make again (about ${PICTURES_COST / 2:.2f} per try). The next step costs {cost}. "
                       f"This video so far: ${t.run_cost():.2f}.",
            "board": board, "fields": [menu(ctx, t)] if ctx["how"] == AUTO else [], "warnings": warn}


async def make_again(ctx, t, kind, payload):
    if prompt := str(payload.get("prompt", "")).strip()[:6000]:
        ctx["pictures"][kind]["prompt"] = prompt
    await make_picture(ctx, t, kind)


async def clip(ctx, t):
    if ctx["how"] == PHOTO or not config.live_media():
        ctx["clip"] = ctx["image"]
        return {"Result": "The picture will move slowly. No AI video was made."}
    prompt, choice = video_prompt(ctx, language(t.profile()), t.lessons()), offer(ctx, t)
    name, out = t.new_file("mp4")
    made = await t.video(t.file(ctx["image"]), prompt, choice, out, audio=True)
    ctx["clip"] = name
    t.keep(name, "clip", prompt, made["cost"])
    return {"Result": "Video created", "Model": choice["name"], "Paid seconds": choice["seconds"],
            "Cost": f"${made['cost']:.2f}" + (" (estimate)" if made["estimated"] else ""), "file": name}


async def text(ctx, t):
    info, lines = t.profile(), [x.strip() for x in ctx["edits"]["lines"].splitlines() if x.strip()][:5]
    ctx["video"], out = t.new_file("mp4")
    source, joined = t.file(ctx["clip"]), None
    if front := ctx.get("pictures", {}).get("front"):
        joined = out.with_name(f"{out.stem}_joined.mp4")
    try:
        if joined:
            await asyncio.to_thread(media.add_intro, t.file(front["file"]), source, joined)
        await asyncio.to_thread(media.cut, joined or source, lines, info["name"], info.get("question") or "", out)
    finally:
        if joined:
            joined.unlink(missing_ok=True)
    seconds, sound = (8.0, False) if source.suffix.lower() in (".jpg", ".png") else media.probe(source)
    t.save_timeline(timeline.single_take(front["file"] if front else None, source.name, seconds, sound, lines, info["name"],
                                         info.get("question") or ""), ctx["video"])
    t.keep(ctx["video"], "video", "Text on screen:\n" + "\n".join(lines))
    return {"Result": "Text and end card added", "file": ctx["video"]}


async def ok_video(ctx, t):
    fields, redo = [dict(key="caption", label="TikTok caption", value=ctx["edits"]["caption"], long=True)], None
    if ctx["how"] == AUTO and config.live_media():
        redo = {"step": "clip", "label": "New video with the chosen model"}
        fields.append(menu(ctx, t))
    return {"context": f"Watch it once with sound. This video has cost ${t.run_cost():.2f} so far.", "file": ctx["video"], "warnings": [],
            "redo": redo, "fields": fields}


async def ready(ctx, t):
    t.outbox("TikTok video", ctx["edits"]["title"], ctx["edits"]["caption"], ctx["video"])
    return {"Result": "In the outbox", "Remember": "Switch on the AI label in TikTok when you post.", "file": ctx["video"]}


def from_text(wish, t):
    products = t.products()
    if not products:
        raise Blocked("Add a product first.")
    hits = [p for p in products if any(k.strip() and k.strip().lower() in wish.lower() for k in p["keywords"].split(","))]
    theme = next((x for x in THEMES[1:] if x.lower().rstrip("s") in wish.lower()), THEMES[0])
    # With a Google key the video is made automatically; without one, the picture moves slowly (free example picture).
    how = AUTO if config.live_media() else PHOTO
    return {"sku": (hits or products)[-1]["sku"], "theme": theme, "how": how, "wish": wish}


BOT = dict(
    id="videos", name="Video maker", job="Invents short TikTok stories and makes the video: idea, picture, movement and text on screen.",
    words="video videos tiktok clip reel short story romantic couple film", allow=["ai", "media", "profile", "products", "outbox"],
    defaults={"budget": 5.5}, can_repeat=True,
    inputs=[dict(key="how", label="How to make it", type="select", options=[AUTO, PHOTO]),
            dict(key="theme", label="Theme", type="select", options=THEMES),
            dict(key="sku", label="Product", type="product", default="STRAP-01"),
            dict(key="wish", label="Special wish (optional)", type="line", optional=True)],
    title=lambda i, store: f"{i['theme']} video", from_text=from_text,
    nodes=[node("brief", "Your business", "data", 0, 1, "Reads the Business page and your product photos."),
           node("idea", "Story idea", "ai", 1, 1, "Invents a moment, the engraving, the prompts and the text on screen."),
           node("ok_idea", "Is the idea good?", "human", 2, 1, "You edit it before any money is spent."),
           node("image", "Create pictures", "ai", 3, 0, "Nano Banana makes two pictures, front and engraving. Each is checked and remade up to twice."),
           node("ok_image", "Are the pictures good?", "human", 4, 0, "You check the strap and the spelling."),
           node("clip", "Create video", "ai", 5, 0, "The video model you chose brings the picture to life."),
           node("text", "Add text", "rule", 6, 1, "Adds the story text and an end card on this computer, for free."),
           node("ok_video", "Is the video good?", "human", 7, 1, "You watch the finished video."),
           node("ready", "Ready to post", "out", 8, 1, "Puts the video and the caption in the outbox.")],
    edges=["brief>idea", "idea>ok_idea", "ok_idea>image", "image>ok_image", "ok_image>clip", "clip>text",
           "text>ok_video", "ok_video>ready"],
    steps=dict(brief=brief, idea=idea, ok_idea=ok_idea, image=image, ok_image=ok_image, clip=clip, text=text,
               ok_video=ok_video, ready=ready),
    actions=dict(regenerate=make_again), estimate=estimate, model_slots=["single_take"])
