"""brand_ad: a premium commercial of about 15 s. The types of ad, their shots, prompts and German texts are in style.yaml.

Steps: prepare > YOU (texts, prompts, engraving) > pictures > YOU > clips > YOU > edit > YOU (video) > outbox (paid runs only).
Nothing is paid before the first approval. Every shot starts from its own picture, made with your product photos and the earlier
pictures as references; the cuts between the shots are made in the edit. In a dry run pictures and clips are free placeholders."""
import asyncio
import re
import tempfile
from pathlib import Path

from app import config, editor, endcard, media, music, prices, timeline
from app.bots import node
from app.flows import Blocked
from workspaces.engraving import catalog, compliance, qc, realism
from workspaces.engraving.styles.story_gift import recipe as gift  # helpers that do not depend on their own scenes
from workspaces.engraving.styles.ugc_story import recipe as ugc

STYLE = None  # set by make_bot
ENGRAVED = "The engraved text stays exactly as in the first frame, letter by letter, sharp and still."


def spec() -> dict:
    return STYLE.spec


def money(x: float) -> str:
    return gift.money(x)


def guard(t, what: str, cost: float) -> None:
    """Stop before a paid step that the video budget does not cover."""
    left = t.video_budget_left()
    if config.live_media() and cost > left:
        raise Blocked(f"The video budget has {money(max(left, 0))} left this month; {what} needs about {money(cost)}. Raise the video budget on the "
                      "Experiments page, choose a cheaper video model on the Settings page, or wait until next month.")


# ---- what you can choose ----
def usable(t, kind: str) -> list[dict]:
    return catalog.usable(t.data_dir("catalog"), config.live_media(), tuple(spec()["types"][kind]["categories"]))


def couples(t) -> list[dict]:
    return [c for c in gift.casts(t) if c["kind"] == "couple"]


def clip_needs(shot: dict) -> float:
    return shot["seconds"] + spec()["clip"]["default_in"]


def offer(ctx: dict, t, shot: dict) -> dict:
    choice = t.video_choice("video")
    wanted = ctx.get("shots", {}).get(shot["id"], {}).get("model") or choice["model"]
    return prices.quote(prices.model(wanted, True), clip_needs(shot), choice["resolution"], True)


def estimate(t, mode: str = "video", kind: str = "premium_gift") -> float:
    """A whole ad when nothing has to be made again."""
    price, shots = config.CALL_PRICES, spec()["types"][kind]["shots"]
    engraved = sum(s.get("engraving") == "always" for s in shots)
    return round(len(shots) * (price["image"] + 2 * price["vision"]) + 2 * engraved * price["vision"] + sum(offer({}, t, s)["cost"] for s in shots), 4)


def form(t) -> dict:
    """The choices of the start form, and the types of ad for the page "Video maker"."""
    types, products = [], {}
    for key, x in spec()["types"].items():
        fits = [[p["id"], p["name"]] for p in usable(t, key)]
        products.update(fits)
        try:
            cost = estimate(t, kind=key)
        except ValueError:  # the chosen video model is not offered any more
            cost = None
        types.append({"id": key, "label": x["label"], "about": f"{x['for']} About 15 s, music and short texts, no voiceover.", "cost": cost,
                      "set": {"ad_type": key}, "ask": ["line1", "line2", "side", "direction", "cast_id", "place"], "products": fits})
    named = lambda name: [[k, v["label"]] for k, v in spec()[name].items()]  # noqa: E731
    return {"ad_types": types, "options": {"ad_type": named("types"), "product_id": list(map(list, products.items())), "direction": named("directions"),
                                           "place": named("places"), "side": list(map(list, spec()["sides"].items())),
                                           "cast_id": [[c["id"], c["label"]] for c in couples(t)]}}


# ---- 1 prepare: from your choices to five shots ----
def words(ctx: dict) -> dict[str, str]:
    """What stands for the {names} in style.yaml."""
    p, way, out = ctx["product"], spec()["directions"][ctx["direction"]], {}
    for role in ("wearer", "giver"):
        person = catalog.person(ctx["cast"], way[role])
        woman = bool(re.match(r"\s*(a|an)\s+([\w-]+\s+){0,3}woman\b", person["description"], re.I))
        out[role], he, his, him = ("the woman", "she", "her", "her") if woman else ("the man", "he", "his", "him")
        out.update({"he": he, "his": his, "him": him} if role == "wearer" else {"g_his": his})
    kind = "apple" if p["apple_watch"] else "classic"
    out.update(place=spec()["places"][ctx["place"]]["prompt"], thing=catalog.CATEGORIES[p["category"]]["english"], box=spec()["box"],
               watch=spec()["watches"][kind], joint=spec()["joints"][kind])
    item = spec()["items"].get(p["category"], spec()["items"]["other"])
    out["old"] = item["old"]
    out.update({k: v.format(**out) for k, v in item.items() if k != "old"})
    return out


def sentence(text: str, known: dict[str, str]) -> str:
    text = " ".join(text.format(**known).split())
    return re.sub(r"(^|[.!?] )([a-z])", lambda m: m[1] + m[2].upper(), text)


def shots(ctx: dict) -> list[dict]:
    return spec()["types"][ctx["ad_type"]]["shots"]


def shot(ctx: dict, sid: str) -> dict:
    return next(s for s in shots(ctx) if s["id"] == sid)


def outside(ctx: dict) -> bool:
    """Whether the engraving can be seen while the product is in use."""
    return ctx["side"] == "outside" or ctx["product"]["category"] != catalog.STRAP


def engraved(ctx: dict, s: dict) -> bool:
    return s.get("engraving") == "always" or (s.get("engraving") == "outside" and outside(ctx))


def chosen(ctx: dict, key: str, options: list[str], what: str) -> str:
    value = ctx.get(key) or (options[0] if options else "")
    if value not in options:
        raise Blocked(f"The chosen {what} cannot be used for this ad. Start again and choose another one.")
    return value


async def prepare(ctx, t):
    ctx["ad_type"] = chosen(ctx, "ad_type", list(spec()["types"]), "type of ad")
    kind, products, people = spec()["types"][ctx["ad_type"]], usable(t, ctx["ad_type"]), couples(t)
    if not products:
        raise Blocked("Add a product with at least 2 real photos to the catalog first (Catalog page), so the ad shows your real product.")
    if not people:
        raise Blocked("Create and approve a cast of the kind Couple first (Catalog page): the same people appear in every shot.")
    ctx["product_id"] = chosen(ctx, "product_id", [p["id"] for p in products], "product")
    ctx["cast_id"] = chosen(ctx, "cast_id", [c["id"] for c in people], "cast")
    for key, name in (("direction", "directions"), ("place", "places"), ("side", "sides")):
        ctx[key] = chosen(ctx, key, list(spec()[name]), key)
    ctx["product"] = next(p for p in products if p["id"] == ctx["product_id"])
    ctx["cast"] = next(c for c in people if c["id"] == ctx["cast_id"])
    known, own = words(ctx), ctx.get("line1") or ctx.get("line2")
    ctx["plan"] = {
        "title": f"{kind['label'].split(': ')[-1].capitalize()}, {ctx['product']['name']}"[:80],
        "engraving": {k: ctx.get(k, "") if own else spec()["engraving"][k] for k in ("line1", "line2")},
        "shots": {s["id"]: {"text": s["text"], "scene": sentence(s["scene"], known), "motion": sentence(s["motion"], known)} for s in kind["shots"]},
        "slogan": kind["slogan_custom"] if ctx["product"]["custom_allowed"] else kind["slogan"], "music_mood": kind["music_mood"], "caption": kind["caption"]}
    ctx["shots"] = {}
    save(ctx, t)
    return {"Product": ctx["product"]["name"], "People": ctx["cast"]["label"], "Shots": len(kind["shots"]), "Engraving": compliance.engraving_text(ctx["plan"])}


def save(ctx: dict, t) -> None:
    t.save_video(template=ctx["ad_type"], angle=ctx["direction"], cast_id=ctx["cast_id"], product_id=ctx["product_id"], cost_mode="video", chosen_by="owner",
                 title=ctx["plan"]["title"], engraving=compliance.engraving_text(ctx["plan"]), hook_text=shots(ctx)[0]["text"])


# ---- 2 your approval of the plan ----
def fields(ctx: dict) -> list[dict]:
    p = ctx["plan"]
    out = [dict(key="title", label="Title", value=p["title"]),
           dict(key="engraving.line1", label="Engraving line 1", value=p["engraving"]["line1"]),
           dict(key="engraving.line2", label="Engraving line 2 (may be empty)", value=p["engraving"]["line2"], optional=True)]
    for s in shots(ctx):
        x, about = p["shots"][s["id"]], f"{s['id']} {s['role']}, {s['seconds']:g} s"
        out += [dict(key=f"{s['id']}.text", label=f"{about}: text on screen (German, may be empty)", value=x["text"], optional=True),
                dict(key=f"{s['id']}.scene", label=f"{s['id']}: what the picture shows (English)", value=x["scene"], long=True),
                dict(key=f"{s['id']}.motion", label=f"{s['id']}: what moves (English)", value=x["motion"], long=True)]
    return [*out, dict(key="slogan", label="Line on the end card (German)", value=p["slogan"]),
            dict(key="music_mood", label="Music mood", value=p["music_mood"], options=list(music.MOODS)),
            dict(key="caption", label="TikTok caption (German)", value=p["caption"], long=True)]


def edited(ctx: dict, values: dict) -> dict:
    p = ctx["plan"]
    out = {**p, "engraving": dict(p["engraving"]), "shots": {k: dict(x) for k, x in p["shots"].items()}}
    for f in fields(ctx):
        if f["key"] in values:
            head, _, part = f["key"].partition(".")
            place, key = (out, head) if not part else (out["engraving"] if head == "engraving" else out["shots"][head], part)
            place[key] = " ".join(values[f["key"]].split())
    return out


def prompt_problems(where: str, text: str) -> list[str]:
    out = [] if 10 <= len(text) <= 1500 else [f"{where}: write 10 to 1500 characters."]
    if compliance.QUOTED.search(text):
        out.append(f"{where}: no text in quotes. The app adds the engraving itself.")
    return out + [f'{where}: no brand names ("{b}").' for b in [*compliance.BRANDS, "apple"] if re.search(rf"\b{re.escape(b)}\b", text.lower())]


def problems(ctx: dict, p: dict) -> tuple[list[str], list[str]]:
    product, lines = ctx["product"], [x for x in p["engraving"].values() if x]
    seen = {"slogan": p["slogan"], "caption": p["caption"], "engraving": " / ".join(lines), **{f"{k} text": x["text"] for k, x in p["shots"].items()}}
    errors, warnings = compliance.text_problems(seen, product)
    if not lines:
        errors.append("Write the engraving.")
    if len(lines) > product["engraving_lines"]:
        errors.append(f"This product has room for {product['engraving_lines']} engraving line(s).")
    errors += [f'Engraving "{x}" has {len(x)} characters; at most {product["engraving_max_chars"]}.' for x in lines if len(x) > product["engraving_max_chars"]]
    errors += [f"{k} text: at most 60 characters, so it can be read in time." for k, x in p["shots"].items() if len(x["text"]) > 60]
    for sid, x in p["shots"].items():
        errors += prompt_problems(f"{sid} picture", x["scene"]) + prompt_problems(f"{sid} motion", x["motion"])
    return errors, warnings


def check_plan(ctx, values) -> list[str]:
    return problems(ctx, edited(ctx, values))[0]


async def ok_plan(ctx, t):
    errors, warnings = problems(ctx, ctx["plan"])
    try:
        cost = f"The whole ad costs about {money(estimate(t, kind=ctx['ad_type']))}, a little more if a shot has to be made again. "
    except ValueError as err:
        cost = f"{err} "
    if ctx["product"]["category"] == catalog.STRAP and not outside(ctx):
        warnings.append("The engraving is on the inner side, as in the catalog. It is shown in S3, before the strap is worn; on the wrist nobody can read it.")
    if not song_for(ctx, t):
        warnings.append("Your music library has no fitting track yet, so this ad would have no music. Add one on the Music page before the last step "
                        "(mood elegant), or choose a sound in TikTok.")
    wish = [f"You asked for: {ctx['wish']}. Change the texts below if they do not fit."] if ctx.get("wish") else []
    return {"context": f"{spec()['types'][ctx['ad_type']]['label']} for {ctx['product']['name']}. {spec()['directions'][ctx['direction']]['label']}. "
                       f"{spec()['places'][ctx['place']]['label']}.\n"
                       + (cost + "Nothing is paid until you approve." if config.live_media() else "This run is a free test with placeholders."),
            "warnings": [f"Must fix: {x}" for x in errors] + wish + warnings, "fields": fields(ctx)}


# ---- 3 pictures ----
def cast_of(ctx: dict, s: dict) -> list[tuple[str, dict]]:
    """(the man / the woman, the person) for everybody in this shot."""
    known, way = words(ctx), spec()["directions"][ctx["direction"]]
    return [(known[role], catalog.person(ctx["cast"], way[role])) for role in s["people"]]


def references(ctx: dict, t, s: dict) -> list[tuple[str, Path]]:
    """(what it is, file), the most important first. The words at the start are what qc.check_story looks for."""
    base, before = t.data_dir("catalog"), [x for x in s.get("after", []) if ctx["shots"].get(x, {}).get("file")]
    photos = catalog.photo_paths(base, ctx["product"]) if s.get("product") else []
    refs = [("the product", p) for p in photos[:2]]
    if not s.get("hands"):
        refs += [(f"the face and hair of {name}", base.parent / x["front"]) for name, x in cast_of(ctx, s) if x.get("front")]
    refs += [(f"the shot before in the same ad ({shot(ctx, x)['role']})", t.file(ctx["shots"][x]["file"])) for x in before]
    refs += [("the product", p) for p in photos[2:]] if s.get("product") == "hero" else []
    return [(what, path) for what, path in refs if path.is_file()][:config.IMAGE_MAX_REFS]


def moved(ctx: dict) -> bool:
    """Whether you want the engraving of a strap on the outside, whatever the catalog says."""
    return ctx["side"] == "outside" and ctx["product"]["category"] == catalog.STRAP


def about_product(ctx: dict) -> str:
    p = ctx["product"]
    return catalog.describe({**p, "inner_side": p["inner_side"].split(";")[0]} if moved(ctx) else p)


def engraving_rule(ctx: dict) -> str:
    p, lines = ctx["product"], [x for x in ctx["plan"]["engraving"].values() if x]
    side, look = ("outer, visible side of the strap", "burned in, a little darker than the leather") if moved(ctx) else (p["engrave_surface"], p["engrave_look"])
    return (f"The engraving is on the {side}: {look}. It is physically laser-engraved into the material, with real depth and slightly darker edges, "
            "it follows the surface and is never printed on or laid over the picture. The ONLY text in the picture is the engraving, exactly: "
            + " / ".join(f'"{x}"' for x in lines) + ". Spell it exactly like this, letter by letter. Nothing else is written anywhere.")


def picture_prompt(ctx: dict, s: dict, refs: list[tuple[str, Path]], lessons: list[str], fix: str = "") -> str:
    p, known = ctx["product"], words(ctx)
    parts = [ctx["plan"]["shots"][s["id"]]["scene"]]
    if refs:
        parts.append("Reference images, in this order: " + "; ".join(f"{n}. {what}" for n, (what, _) in enumerate(refs, 1)) + ".")
    for name, person in cast_of(ctx, s):
        look = spec()["clothes"]["woman" if name == "the woman" else "man"]
        if s.get("hands"):
            parts.append(f"Only the hands and wrists of {name} are visible, no face. The sleeves belong to {look}.")
        else:
            parts.append(f"{name.capitalize()} is {realism.CLOTHES.sub('', person['description'])}. In this picture {name} wears exactly this: {look}. "
                         "Ignore the clothes in the reference images of the face.")
    if any(what.startswith("the shot before") for what, _ in refs):
        parts.append("Same people, clothes, table, gift box, watch and light as in the shots before; only the action and the framing are new.")
    parts.append(f"Place: {known['place']}.")
    if s.get("product"):
        parts += [f"The product: {about_product(ctx)}.", realism.LOCK.format(thing=known["thing"]), realism.scale(p)]
    if p["category"] == catalog.STRAP and s["people"]:
        parts.append(realism.WATCH_RULE)
        if s["role"] == "hero":
            parts.append(realism.STRAP_FIT if outside(ctx) else realism.STRAP_RULES)
    parts += [realism.GRAVITY, realism.STORY_HANDS if s["people"] else "No people and no hands."]
    if engraved(ctx, s):
        parts.append(engraving_rule(ctx))
    else:
        parts += (["The engraved part of the product is turned away or outside the picture."] if s.get("product") else []) + [realism.NO_TEXT]
    parts += [spec()["look"].strip(), realism.PHOTO, realism.ADULTS]
    if fix:
        parts.append(f"The last try had this mistake, avoid it: {fix}")
    if lessons:
        parts.append("Also follow: " + " ".join(lessons))
    return " ".join(x.strip() for x in parts if x)


async def make_picture(ctx: dict, t, s: dict) -> None:
    refs, shows, lessons = references(ctx, t, s), engraved(ctx, s), t.lessons(role=s["role"]).get("picture", [])
    lines = [x for x in ctx["plan"]["engraving"].values() if x]
    check = lambda out: qc.check_story(t, s["id"], out, thing=words(ctx)["thing"], size=realism.scale(ctx["product"]), refs=refs,  # noqa: E731
                                       people=bool(s["people"]), product=bool(s.get("product")), engraving=ctx["plan"] if shows else None)
    made = await ugc.picture(ctx, t, s["id"], s["role"], lambda fix: picture_prompt(ctx, s, refs, lessons, fix), refs, check,
                             engraving=lines if shows else None, note=spec()["places"][ctx["place"]]["label"])
    if made["wrong_text"] and (photo := ugc.hero(ctx, t)):  # better plain words on a real photo than a misspelled engraving
        name, out = t.new_file("jpg")
        await asyncio.to_thread(endcard.written, photo, lines, out)
        t.keep(name, "picture", "The engraving, written on your product photo by the app", 0.0, s["role"])
        made.update(file=name, flag="", badges=[["warn", f"The AI spelled the engraving wrong {made['tries']} times, so the app wrote it on your product photo. "
                                                         "Press Make again to let the AI try once more."]])
    ctx["shots"][s["id"]] = {**({"model": m} if (m := ctx["shots"].get(s["id"], {}).get("model")) else {}), **made}


async def pictures(ctx, t):
    ctx["plan"] = edited(ctx, ctx.get("edits", {}))
    save(ctx, t)
    todo = [s for s in shots(ctx) if s["id"] not in ctx["shots"]]
    guard(t, "the pictures", len(todo) * ugc.PICTURE())
    for s in todo:  # one after the other: a later picture copies the earlier ones
        await make_picture(ctx, t, s)
    return {"Result": f"{len(ctx['shots'])} pictures", "Look at": [f"{k}: {x['flag']}" for k, x in ctx["shots"].items() if x.get("flag")]}


async def ok_pictures(ctx, t):
    board = []
    for s in shots(ctx):
        made, plan = ctx["shots"][s["id"]], ctx["plan"]["shots"][s["id"]]
        board.append({"id": s["id"], "role": s["role"], "kind": "picture", "file": made["file"], "approved": made["approved"], "prompt": plan["scene"],
                      "note": "References: " + (", ".join(made["refs"]) or "none"), "problem": ctx.get("problems", {}).get(s["id"]),
                      "badges": [*ugc.badges(made), ["info", f"Then this moves: {plan['motion']}"]], "actions": ["approve", "regenerate"]})
    try:
        cost = f"Next: {len(board)} clips, about {money(sum(clip_cost(ctx, t, s) for s in shots(ctx)))}. "
    except ValueError as err:
        cost = f"{err} "
    return {"context": "Each picture is the first moment of its clip. Look at the product, the hands and the engraving yourself. If you make an early picture "
                       f"again, also make the later ones again, because they copy it.\n{cost}This ad so far: {money(t.run_cost())}.",
            "board": board, "fields": [], "warnings": []}


def check_pictures(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["shots"].items() if not x["approved"]]
    return [f"Approve every picture first ({', '.join(missing)})."] if missing else []


# ---- 4 clips ----
def motion(ctx: dict, t, s: dict) -> str:
    """The motion prompt; after a failed check also what was wrong. The clip makes its own sound: the click, the box, the room."""
    tries = ctx["shots"][s["id"]].get("clip_tries", [])
    parts = [ctx["plan"]["shots"][s["id"]]["motion"], ENGRAVED if engraved(ctx, s) else "",
             realism.STORY_MOTION.replace("No readable text. No sound.", "No new text appears, no subtitles."),
             f"Sound: {s['sound']}. Only these natural sounds: nobody speaks, no voices, no music."]
    if lessons := t.lessons(role=s["role"]).get("video", []):
        parts.append("Also: " + " ".join(lessons))
    if tries and tries[-1].get("fix"):
        parts.append(f"The last try had this mistake, avoid it: {tries[-1]['fix']}")
    return " ".join(x for x in parts if x)


def clip_cost(ctx: dict, t, s: dict) -> float:
    """With its check. A clip that was already sent costs nothing more."""
    price = offer(ctx, t, s)
    sent = t.video_sent(t.file(ctx["shots"][s["id"]]["file"]), motion(ctx, t, s), price, audio=True, scene=s["id"])
    return config.CALL_PRICES["vision"] + (0 if sent else price["cost"])


async def check_clip(ctx: dict, t, s: dict, clip: Path, begin: float) -> dict:
    """Look at the start, the middle and the end of the part that is used."""
    thing = words(ctx)["thing"]
    if not config.live_media():
        return await qc.check_clip(t, s["id"], [], thing=thing)
    end = min(begin + s["seconds"], media.probe(clip)[0]) - 0.1
    refs = catalog.photo_paths(t.data_dir("catalog"), ctx["product"], 2) if s.get("product") else []
    with tempfile.TemporaryDirectory(prefix="frames-") as tmp:
        frames = [Path(tmp) / f"{i}.jpg" for i in range(3)]
        for at, out in zip((begin, (begin + end) / 2, end), frames):
            await asyncio.to_thread(editor._run, ["-ss", f"{max(at, 0):.2f}", "-i", str(clip), "-frames:v", "1", "-vf", "scale=720:-2", str(out)])
        return await qc.check_clip(t, s["id"], [f for f in frames if f.is_file()], thing=thing, refs=refs, engraving=ctx["plan"] if engraved(ctx, s) else None)


async def make_clip(ctx: dict, t, s: dict) -> None:
    """One clip, made again once if the check finds something. The tries are kept in the run, so a stop pays for nothing twice."""
    made = ctx["shots"][s["id"]]
    tries = made.setdefault("clip_tries", [])
    while not tries or (tries[-1]["retry"] and len(tries) <= spec()["checks"]["new_tries"]):
        choice, prompt, (name, out) = offer(ctx, t, s), motion(ctx, t, s), t.new_file("mp4")
        try:
            info = await t.video(t.file(made["file"]), prompt, choice, out, audio=True, scene=s["id"], free=not config.live_media())
        except Blocked:
            if tries:  # no money for the second try: you see the first one with its reason
                break
            raise
        t.keep(name, "clip", prompt, info["cost"], s["role"])
        begin = round(min(spec()["clip"]["default_in"], max(choice["seconds"] - s["seconds"], 0)), 2)
        tries.append({"fix": "", "retry": False, "reason": "", "badges": [["warn", "Clip not checked"]], "clip": name, "clip_in": begin, "clip_seconds": choice["seconds"],
                      "clip_info": {"model": choice["name"], "seconds": choice["seconds"], "resolution": choice["resolution"], **info}})
        tries[-1].update(await check_clip(ctx, t, s, out, begin))
    best = next((x for x in tries if not x["retry"]), tries[-1])
    still = bool(best.get("wrong_text"))  # better a picture with the right words than a clip with wrong ones
    flag = f"{best['reason']} Tried {len(tries)} time(s); look at it yourself." if best["retry"] and not still else ""
    made.update({k: best[k] for k in ("clip", "clip_in", "clip_seconds", "clip_info")}, clip_ok=False, clip_flag=flag, keep_picture=still,
                clip_badges=[["warn", f"The engraving changed in the clip {len(tries)} time(s), so the ad shows the picture with a slow zoom."]] if still else best["badges"])


async def clips(ctx, t):
    todo = [s for s in shots(ctx) if not ctx["shots"][s["id"]].get("clip")]
    guard(t, f"{len(todo)} clip(s)", sum(clip_cost(ctx, t, s) for s in todo) if config.live_media() else 0)
    for s in todo:
        await make_clip(ctx, t, s)
    return {"Result": f"{len(todo)} clip(s) made" + ("" if config.live_media() else ", free placeholders"),
            "Look at": [f"{k}: {x['clip_flag']}" for k, x in ctx["shots"].items() if x.get("clip_flag")]}


def clip_latest(ctx: dict, s: dict) -> float:
    return round(max(ctx["shots"][s["id"]]["clip_seconds"] - s["seconds"], 0.0), 2)


async def ok_clips(ctx, t):
    board, choice = [], t.video_choice("video")
    for s in shots(ctx):
        made = ctx["shots"][s["id"]]
        board.append({"id": s["id"], "role": s["role"], "kind": "clip", "file": made["file"] if made["keep_picture"] else made["clip"], "clip_in": made["clip_in"],
                      "clip_max": clip_latest(ctx, s), "approved": made["clip_ok"], "made": made["clip_info"], "motion": ctx["plan"]["shots"][s["id"]]["motion"],
                      "note": f"{s['seconds']:g} s of this clip are used, with its own sound: {s['sound']}.", "problem": ctx.get("problems", {}).get(s["id"]),
                      "badges": [*made["clip_badges"], *([["bad", made["clip_flag"]]] if made["clip_flag"] else [])], "model": made.get("model") or choice["model"],
                      "models": prices.options(clip_needs(s), choice["resolution"], True),
                      "actions": ["approve", "regenerate", *([] if made["keep_picture"] else ["clip_set"])]})
    return {"context": "Play each clip with sound: hands, product, engraving, and no voices. Set where it starts. Not good? Make it again, also with another model; "
                       f"the price is next to each model. This ad so far: {money(t.run_cost())}.", "board": board, "fields": [], "warnings": []}


def check_clips(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["shots"].items() if not x.get("clip_ok")]
    return [f"Approve every clip first ({', '.join(missing)})."] if missing else []


# ---- the buttons on the boards ----
async def act_approve(ctx, t, item, payload):
    ctx["shots"][item]["clip_ok" if payload.get("what") == "clip" else "approved"] = bool(payload.get("approved", True))


async def act_regenerate(ctx, t, item, payload):
    s, plan, made = shot(ctx, item), ctx["plan"]["shots"][item], ctx["shots"][item]
    key = "motion" if payload.get("what") == "clip" else "scene"
    text = " ".join(str(payload.get("motion" if key == "motion" else "prompt", "")).split())
    if text:
        if wrong := prompt_problems(item, text):
            raise ValueError(" ".join(wrong))
        plan[key] = text
    if key == "scene":
        guard(t, "a new picture", ugc.PICTURE())
        return await make_picture(ctx, t, s)
    if payload.get("model"):
        made["model"] = prices.model(str(payload["model"]), True)["id"]
    old = made.pop("clip_tries", [])
    try:
        guard(t, "a new clip", clip_cost(ctx, t, s))
        await make_clip(ctx, t, s)
    except BaseException:
        if not made.get("clip_tries"):
            made["clip_tries"] = old
        raise


async def act_clip_set(ctx, t, item, payload):
    ctx["shots"][item]["clip_in"] = round(min(max(float(payload["clip_in"]), 0.0), clip_latest(ctx, shot(ctx, item))), 2)


# ---- 5 edit ----
def text_items(ctx: dict) -> list[dict]:
    """The quiet German lines, one per shot at most. They are normal texts, so the browser editor can change or remove them."""
    look, out, start = spec()["text"], [], 0
    w, h = 1080, 1920
    x = (0.06 + 1 - spec()["captions"]["safe_right"]) / 2 * w  # keep clear of TikTok's buttons on the right
    shade = {"x": 0, "y": 3, "blur": 12, "color": "#000000", "opacity": .8}
    for s in shots(ctx):
        n, words_ = editor.frames(s["seconds"]), ctx["plan"]["shots"][s["id"]]["text"]
        if words_:
            lines = timeline.wrap(words_, look["font"], look["size"], 0.76 * w)
            out.append(timeline.text(f"line-{s['id']}", "captions", start + editor.frames(look["delay"]), start + n, lines,
                                     timeline.style(look["font"], look["size"], look["colour"], shadow=shade), x, look["y"] * h, animation={"preset": "fade", "frames": 8}))
        start += n
    return out


async def end_card(ctx: dict, t) -> dict:
    card = spec()["end_card"]
    out = {**card, "line": ctx["plan"]["slogan"], "question": card["address"], "snow": False,
           "small": gift.END_LINE if ctx["product"]["category"] == catalog.STRAP else ""}
    name, path = t.new_file("mp4")
    await asyncio.to_thread(endcard.background, ugc.hero(ctx, t), out, card["seconds"], path)
    return {**out, "clip": name}


def song_for(ctx: dict, t) -> dict | None:
    """A track of the wanted mood, or of the nearest mood your library has."""
    moods = dict.fromkeys([ctx["plan"]["music_mood"], "elegant", "romantic", "warm"])
    return next((x for m in moods if (x := music.pick(t.data_dir("music").parent, m, config.live_media()))), None)


async def assemble(ctx, t):
    p, segs = ctx["plan"], []
    for s in shots(ctx):
        made = ctx["shots"][s["id"]]
        segs.append(editor.Segment("still", t.file(made["file"]), s["seconds"], zoom="in") if made["keep_picture"] else
                    editor.Segment("clip", t.file(made["clip"]), s["seconds"], clip_in=min(made["clip_in"], clip_latest(ctx, s)), mute=False))
    song = song_for(ctx, t)
    ctx["music"], ctx["music_is"] = (song["id"], song["mood"]) if song else ("", "")
    ctx["video"], out = t.new_file("mp4")
    info = await asyncio.to_thread(editor.build, segs, [], out, hook="", captions=spec()["captions"], card=await end_card(ctx, t), audio=spec()["audio"],
                                   music=song, ambience=gift.ambience(ctx, t), texts=text_items(ctx))
    ctx["length"], version = info["seconds"], t.save_timeline(info["timeline"], ctx["video"])
    if song:
        await asyncio.to_thread(music.without, info["timeline"], out.parent, out, out.parent / "videos" / str(t.run_id) / f"v{version:04d}-nomusic.mp4")
    t.keep(ctx["video"], "video", f"Engraving: {compliance.engraving_text(p)}\n" + "\n".join(f"{k}: {x['text'] or x['scene']}" for k, x in p["shots"].items()))
    return {"Result": "Ad edited" if config.live_media() else "Test ad edited", "Length": f"{ctx['length']:.1f} s", "file": ctx["video"]}


async def ok_video(ctx, t):
    warn, wanted = [], ctx["plan"]["music_mood"]
    if not ctx["music"]:
        warn.append(f"No music: the library has no kept track with the mood {wanted}. This kind of ad lives from its music. Add a track on the Music page and make it "
                    "again, or download it without music and choose a sound in TikTok.")
    elif ctx["music_is"] != wanted:
        warn.append(f"The library has no kept track with the mood {wanted}, so a {ctx['music_is']} one is used.")
    text = f"Watch it once with sound. This ad cost {money(t.run_cost())}." if config.live_media() else \
        "A free test: check the order of the shots, the texts and the timing. Do not post it."
    return {"context": text, "file": ctx["video"], "can_edit": True, "warnings": warn,
            "fields": [dict(key="caption", label="TikTok caption", value=ctx["plan"]["caption"], long=True)]}


# ---- how a run starts ----
def from_text(wish, t):
    return {"wish": wish}


def make_bot(style) -> dict:
    global STYLE
    STYLE = style
    b, ask = style.spec["bot"], lambda key, label, **k: dict(key=key, label=label, type="select", options=[], optional=True, **k)
    nodes = [node("prepare", "Your choices", "data", 0, 0, "Fills the shots of this type of ad with your product, people and place."),
             node("ok_plan", "Plan OK?", "human", 1, 0, "You can change the engraving, every text and every prompt. Nothing is paid yet."),
             node("pictures", "Pictures", "ai", 2, 0, "One picture per shot, made with your product photos and the earlier pictures. Each is checked."),
             node("ok_pictures", "Pictures OK?", "human", 3, 0, "You approve or remake each picture."),
             node("clips", "Clips", "ai", 4, 0, "Every picture becomes a real clip with its own sound. Three frames of each are checked."),
             node("ok_clips", "Clips OK?", "human", 5, 0, "You approve each clip and set where it starts."),
             node("assemble", "Edit", "rule", 6, 0, "1080x1920: cuts, short texts, music, end card with your real product photo. Free."),
             node("ok_video", "Ad OK?", "human", 7, 0, "You watch it with sound. You can open it in the editor."),
             node("ready", "Done", "out", 8, 0, "Tests stay on the Videos page; paid ones go to the outbox.")]
    return dict(
        id=b["id"], name=b["name"], job=b["job"], words=b["words"], allow=["ai", "media", "profile", "products", "outbox"],
        defaults={"budget": 50.0, "every_days": 0}, can_repeat=False,
        inputs=[ask("ad_type", "Type of ad"), ask("product_id", "Product"),
                dict(key="line1", label="Engraving line 1 (empty: an example)", type="line", optional=True),
                dict(key="line2", label="Engraving line 2", type="line", optional=True),
                ask("side", "Engraving on a strap"), ask("direction", "Who gives it"), ask("cast_id", "People"), ask("place", "Place")],
        title=lambda i, store: style.spec["types"].get(i.get("ad_type"), {}).get("label", "Branded ad"), from_text=from_text,
        nodes=nodes, edges=[f"{a['id']}>{z['id']}" for a, z in zip(nodes, nodes[1:])],
        steps=dict(prepare=prepare, ok_plan=ok_plan, pictures=pictures, ok_pictures=ok_pictures, clips=clips, ok_clips=ok_clips, assemble=assemble,
                   ok_video=ok_video, ready=ugc.ready),
        validate=dict(ok_plan=check_plan, ok_pictures=check_pictures, ok_clips=check_clips, ok_video=gift.check_video),
        actions=dict(approve=act_approve, regenerate=act_regenerate, clip_set=act_clip_set), estimate=estimate, form=form, model_slots=["video"])
