"""ugc_story: a 25-35 s story ad for any product, built from the templates in style.yaml.

Steps: brief > pick experiment > YOU (variant) > plan > critic > YOU (plan) > places > YOU (places) > voice > YOU (each line,
paid runs only) > shots > YOU (shots) > AI clips > YOU (clips) > edit > YOU (video) > outbox (paid runs only).
Every AI picture and clip is checked by a vision model and made again once if something is wrong; then you decide.
While style.yaml says dry_run_only, the bot stops before anything could be paid. In a dry run voice, AI pictures and clips are
free placeholders. rules.py holds the checks of the plan."""
import asyncio
import copy
import json
import re
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from app import ai, config, dryrun, editor, endcard, media, music, prices, tts
from app.bots import node
from app.flows import Blocked
from workspaces.engraving import catalog, compliance, critic, experiments, footage, qc, realism
from workspaces.engraving.styles.story_gift import recipe as gift  # its helpers that do not depend on its scenes
from workspaces.engraving.styles.ugc_story import rules

STYLE = None  # set by make_bot
FIELDS = (("template", "Story template"), *gift.VARIANT_FIELDS)


def spec() -> dict:
    return STYLE.spec


def paid() -> bool:
    return config.live_media() or bool(config.text_model())


def usable(t) -> list[dict]:
    """Products that at least one switched-on template can show."""
    kinds = {c for k in spec()["variants"]["template"] for c in spec()["templates"][k]["categories"]}
    return catalog.usable(t.data_dir("catalog"), config.live_media(), tuple(kinds))


def estimate(t, mode: str, template: str = "gift_story") -> float:
    """A whole video in this cost mode, before new tries: counted on the example plan, every clip at its longest."""
    price, beats, all_clips = config.CALL_PRICES, spec()["templates"][template]["beats"], rules.every_shot(spec(), mode)
    made = json.loads((STYLE.folder / "examples" / f"{template}.json").read_text(encoding="utf-8"))
    if all_clips:
        made = rules.normalize(made, spec(), made, mode)
    drawn = [s for _, s in rules.shots(made) if not s["source"].startswith("real_")]
    pictures = len(drawn) + len({s["location"] for s in drawn})
    total = 2 * price["idea"] + pictures * price["image"] + (pictures + 1) * price["vision"] + len(made["beats"]) * price["tts"]
    longest = [(b["max"] + spec()["clip"]["default_in"], bool(b.get("talk"))) for b in beats if mode in b.get("clip", [])]
    if all_clips:
        at, row = {s["id"]: (b, s) for b, s in rules.shots(made)}, rules.lengths(made, spec())
        longest = [(s["seconds"] + spec()["clip"]["speak_room" if (talks := rules.speaks(*at[s["id"]])) else "default_in"], talks)
                   for r in row for s in r["shots"] if at[s["id"]][1]["source"] != "real_clip"]
    if longest:
        choice = t.video_choice(mode)
        total += sum(prices.quote(prices.model(choice["model"], talks), x, choice["resolution"], talks)["cost"] + price["vision"] for x, talks in longest)
    return round(total, 4)


# ---- 1 brief and 2 pick ----
async def brief(ctx, t):
    if spec().get("dry_run_only") and paid():
        raise Blocked("This bot is still locked for paid videos, so it stopped before the first step. Nothing was paid. "
                      "To unlock it, set dry_run_only to false in styles/ugc_story/style.yaml and deploy.")
    products, people, warn = usable(t), gift.casts(t), []
    if not products:
        raise Blocked("Add a product with at least 2 real photos to the catalog first (Catalog page).")
    if not people:
        raise Blocked("Create and approve a cast first (Catalog page): the same people appear in every shot.")
    if all(p["example"] for p in products):
        warn.append("Only example products are in the catalog. Add your real products with 2-4 photos each.")
    if people is catalog.DEMO_CASTS:
        warn.append("No approved cast yet, so a demo cast without photos is used (dry run only).")
    ctx["cost_mode"] = ctx.get("cost_mode") if ctx.get("cost_mode") in spec()["cost_modes"] else spec()["default_cost_mode"]
    ctx["brief_warnings"] = warn
    return {"Products": len(products), "Casts": len(people), "Cost mode": ctx["cost_mode"], "Warnings": warn}


def laser_products(t) -> list[str]:
    """Products with a real laser clip. A paid maker video needs one, because AI lasers look fake."""
    base = t.data_dir("catalog")
    return [p["id"] for p in usable(t) if any(f["kind"] == "laser" and f["source"] == "real_clip" for f in footage.for_product(p, base))]


async def pick(ctx, t):
    chosen, laser = spec(), laser_products(t)
    wait = [k for k in chosen["variants"]["template"] if chosen["templates"][k].get("needs_footage") and paid() and not laser]
    if ctx.get("template") in wait:
        raise Blocked(f"{chosen['templates'][ctx['template']]['label']} needs a real clip of the laser first. Film it and add it under Real footage "
                      "on the Catalog page.")
    if wait:
        chosen = {**chosen, "variants": {**chosen["variants"], "template": [k for k in chosen["variants"]["template"] if k not in wait]}}
    if ctx.get("template") in chosen["variants"]["template"]:  # you chose the template when you started the run
        chosen = {**chosen, "variants": {**chosen["variants"], "template": [ctx["template"]]}}
    products = usable(t)
    if wanted := ctx.get("product_id"):  # you chose the product when you started the run
        products = [p for p in products if p["id"] == wanted]
        if not experiments.allowed(chosen, "template", {}, [], products):
            raise Blocked("This story does not work with the chosen product. Choose another product or another kind of ad.")
    ctx["variant"], ctx["why"] = experiments.pick(chosen, t.videos(), gift.casts(t), products)
    if paid() and chosen["templates"][ctx["variant"]["template"]].get("needs_footage") and ctx["variant"]["product_id"] not in laser:
        if ctx.get("product_id"):
            raise Blocked("This story needs a real clip of the laser for the chosen product first. Add it under Real footage on the Catalog page.")
        ctx["variant"]["product_id"] = laser[0]
    ctx["picked"] = dict(ctx["variant"])
    t.save_video(**ctx["variant"], cost_mode=ctx["cost_mode"], chosen_by="scheduler")
    return {"Chosen": ", ".join(f"{k}={v}" for k, v in ctx["variant"].items()), "Why": ctx["why"]}


def options(ctx) -> dict[str, list[str]]:
    opts = {k: list(spec()["variants"][k]) for k in ("template", "angle", "hook_type", "engraving_tone", "occasion")}
    return {**opts, "cast_id": list(ctx["cast_kinds"]), "product_id": list(ctx["product_kinds"]), "cost_mode": list(spec()["cost_modes"])}


async def ok_variant(ctx, t):
    ctx["cast_kinds"] = {c["id"]: c["kind"] for c in gift.casts(t)}
    ctx["product_kinds"] = {p["id"]: p["category"] for p in usable(t)}
    ctx["laser_products"] = laser_products(t)
    opts = options(ctx)
    about = "\n".join(f"{k}: {v['for']}." for k, v in spec()["templates"].items() if v["enabled"])
    try:
        cost = "A paid video costs about " + ", ".join(f"{gift.money(estimate(t, m, ctx['variant']['template']))} in {m} mode" for m in spec()["cost_modes"]) + "."
    except ValueError as err:  # the chosen video model is not offered any more
        cost = str(err)
    return {"context": f"{ctx['why']}\nChange anything before the plan is written.\n{about}\n{cost}" + ("" if paid() else " This run is a free test."),
            "warnings": ctx.get("brief_warnings", []),
            "fields": [*(dict(key=k, label=label, value=ctx["variant"][k], options=opts[k]) for k, label in FIELDS),
                       dict(key="cost_mode", label="Cost mode", value=ctx["cost_mode"], options=opts["cost_mode"])]}


def check_variant(ctx, values) -> list[str]:
    opts = options(ctx)
    errors = [f"{k}: unknown value {values.get(k)!r}." for k in opts if k in values and values[k] not in opts[k]]
    if errors:
        return errors
    v = {**ctx["variant"], **{k: x for k, x in values.items() if k in opts}}
    template, compat = spec()["templates"][v["template"]], spec()["compat"]
    if v["angle"] not in template["angles"]:
        errors.append(f"{template['label']} works with these angles: {', '.join(template['angles'])}.")
    if ctx["product_kinds"][v["product_id"]] not in template["categories"]:
        errors.append(f"{template['label']} does not fit this product.")
    if paid() and template.get("needs_footage") and v["product_id"] not in ctx["laser_products"]:
        errors.append(f"{template['label']} needs a real clip of the laser for this product first (Catalog page, Real footage).")
    kind = compat["angle_cast"].get(v["angle"])
    if kind and ctx["cast_kinds"][v["cast_id"]] != kind:
        errors.append(f"The angle {v['angle']} needs a cast of the kind {kind}.")
    if v["engraving_tone"] not in compat["angle_tones"].get(v["angle"], [v["engraving_tone"]]):
        errors.append(f"The angle {v['angle']} works with these tones: {', '.join(compat['angle_tones'][v['angle']])}.")
    if v["angle"] not in compat["occasion_angles"].get(v["occasion"], [v["angle"]]):
        errors.append(f"The occasion {v['occasion']} does not fit the angle {v['angle']}.")
    return errors


# ---- 3 plan ----
def problems(ctx: dict, made, t) -> tuple[list[str], list[str]]:
    if not isinstance(made, dict):
        return ["The answer was not a JSON object."], []
    if errors := STYLE.validate(made):
        return errors, []
    return rules.check(made, spec(), ctx["product"], ctx["variant"], ctx.get("recent_check", []), ctx["footage"], ctx.get("written_for", ""))


def real_shots(ctx: dict, t) -> list[dict]:
    return footage.for_product(ctx["product"], t.data_dir("catalog"))


def example(ctx: dict) -> dict:
    """The example plan of this template, with your real shots where they fit. A real engraving also changes the example's text."""
    text = (STYLE.folder / "examples" / f"{ctx['variant']['template']}.json").read_text(encoding="utf-8")
    made, real = json.loads(text), ctx["footage"]
    if engraved := next((f for f in real if f["engraving"]), None):
        old, new = made["engraving"], footage.lines(engraved["engraving"])
        for before, after in ((f"{old['line1']} {old['line2']}", " ".join(x for x in new if x)), (old["line1"], new[0]), (old["line2"], new[1])):
            text = text.replace(json.dumps(before, ensure_ascii=False)[1:-1], json.dumps(after, ensure_ascii=False)[1:-1])
        made = json.loads(text)
        for b, s in rules.shots(made):
            if shows_engraving({"plan": made}, b, s) and s["source"] == "ai_still":
                s.update(source=engraved["source"], footage_id=engraved["id"])
                s.pop("motion", None)
                break
    turn = {}
    for b, s in rules.shots(made):
        need = rules.beat_spec(spec(), made["template"], b["role"]).get("footage")
        fits = [f["id"] for f in real if f["source"] == s["source"] and not f["engraving"] and (f["kind"] == need if need else f["kind"] != "laser")]
        if fits and s["source"] in rules.REAL and not s.get("footage_id"):
            n = turn[need, s["source"]] = turn.get((need, s["source"]), -1) + 1
            s["footage_id"] = fits[n % len(fits)]
    return made


async def plan(ctx, t):
    edits = ctx.get("edits", {})
    for k, _ in FIELDS:
        ctx["variant"][k] = edits.get(k, ctx["variant"][k])
    ctx["cost_mode"] = edits.get("cost_mode", ctx["cost_mode"])
    by = "owner" if any(ctx["variant"][k] != v for k, v in ctx["picked"].items()) else "scheduler"
    t.save_video(**ctx["variant"], cost_mode=ctx["cost_mode"], chosen_by=by)
    ctx["product"] = catalog.product(t.data_dir("catalog"), ctx["variant"]["product_id"])
    ctx["cast"] = next((c for c in gift.casts(t) if c["id"] == ctx["variant"]["cast_id"]), None)
    if not ctx["product"] or not ctx["cast"]:
        raise Blocked("The chosen cast or product is not in the catalog any more. Run the bot again.")
    ctx["footage"] = [{k: f[k] for k in ("id", "source", "kind", "shows", "engraving", "seconds", "orientation")} for f in real_shots(ctx, t)]
    ctx["recent"] = [{"title": p.get("title", ""), "engraving": compliance.engraving_text(p), "hook_text": rules.hook_text(p)}
                     for p in t.recent("plan", 30)]
    ctx["plan_notes"] = []
    ready = lambda made: rules.normalize(made, spec(), ctx["variant"], ctx["cost_mode"]) if isinstance(made, dict) else made  # noqa: E731

    if not config.text_model():  # dry run: the example plan of this template
        ctx["recent_check"], first = [], example(ctx)
        ctx["written_for"] = first.pop("written_for")
        made = ready(first)
        if ctx["product"]["category"] != ctx["written_for"]:
            ctx["plan_notes"].append(f"Dry run: this example is written for a product of the kind {ctx['written_for']}. The AI writes a new plan for "
                            "your product; here you would have to change the texts by hand.")
    else:
        gift.guard(t, ctx, "idea", 2 * config.CALL_PRICES["idea"])
        ctx["recent_check"] = ctx["recent"]
        system, content = STYLE.prompt + gift.taught(t.lessons()), plan_content(ctx, t)
        made = ready(await t.ai_json(system, content))
        errors, _ = after_repair(ctx, made, t)
        if errors:  # ask once more with exactly what is wrong
            again = ready(await t.ai_json(system, content + "\n" + ai.outside(json.dumps(made, ensure_ascii=False), "your_previous_answer")
                                          + "\n" + ai.outside("\n".join(errors), "problems_to_fix")
                                          + "\nFix every problem. Keep everything that was fine. Answer with the whole JSON object again."))
            if isinstance(again, dict):
                made = again
        if STYLE.validate(made) if isinstance(made, dict) else True:
            raise ValueError("The AI did not write a complete plan, twice. Press Try this step again.")
    ctx["plan"], ctx["critic"] = made, {"changes": [], "open": []}
    for old in ("places", "shots", "voices", "skip"):  # a new plan starts from scratch
        ctx.pop(old, None)
    save_texts(ctx, t)
    return {"Title": made["title"], "Engraving": compliance.engraving_text(made), "Shots": len(rules.shots(made)),
            "Missing footage": [m["what"] for m in made["missing_footage"]]}


def after_repair(ctx: dict, made, t) -> tuple[list[str], list[str]]:
    """What is still wrong after the critic's free, automatic fixes. Nobody pays for a new plan because of something they repair."""
    fits = isinstance(made, dict) and not STYLE.validate(made)
    return problems(ctx, critic.repair(made, ctx["product"])[0] if fits else made, t)


async def critic_step(ctx, t):
    """Fixed rules first (free), then a second AI call that looks at the whole plan. Your later edits always win."""
    p, changes = critic.repair(ctx["plan"], ctx["product"])
    still_open, note = [], "Fixed rules only (dry run)."
    if config.text_model():
        gift.guard(t, ctx, "idea", config.CALL_PRICES["idea"])
        facts = {"product": catalog.describe(ctx["product"]), "size_mm": ctx["product"]["size_mm"], "handling": ctx["product"]["handling"]}
        answer = await t.ai_json(critic.PROMPT, ai.outside(json.dumps(facts, ensure_ascii=False), "product") + "\n"
                                 + ai.outside(json.dumps(p, ensure_ascii=False), "plan"), kind="critic")
        if isinstance(answer, dict) and isinstance(answer.get("findings"), list):
            p, more, still_open = critic.merge(p, answer, lambda x: STYLE.validate(x) or problems(ctx, x, t)[0])
            changes, note = changes + more, "Fixed rules and AI critic."
        else:
            note = "Fixed rules only: the AI critic gave no usable answer."
            ctx["plan_notes"].append("The AI critic gave no usable answer, so only the fixed rules checked this plan.")
    ctx["plan"], ctx["critic"] = p, {"changes": changes, "open": still_open}
    ctx["plan_errors"], ctx["plan_warnings"] = problems(ctx, p, t)
    return {"Result": note, "Changed": [f"{c['shot_id']}: {c['problem']} {c['fix']}" for c in changes],
            "Look at": [f"{c['shot_id']}: {c['problem']} {c['fix']}" for c in still_open], "Problems": ctx["plan_errors"]}


def save_texts(ctx: dict, t) -> None:
    p = ctx["plan"]
    t.save_video(title=p["title"], engraving=compliance.engraving_text(p), hook_text=rules.hook_text(p))


def plan_content(ctx: dict, t) -> str:
    v, p, c = ctx["variant"], ctx["product"], ctx["cast"]
    template, facts = spec()["templates"][v["template"]], catalog.CATEGORIES[p["category"]]
    all_clips = rules.every_shot(spec(), ctx["cost_mode"])
    beats = [{"role": b["role"], "seconds": f"{b['min']}-{b['max']}", "job": b["job"], "shots": "1" if all_clips else f"{b['shots'][0]}-{b['shots'][1]}",
              "people_allowed": b["people"], "product": b["product"], "sources_allowed": b.get("source", ["real_photo", "real_clip", "ai_still"]),
              "ai_clip_allowed": all_clips and not b.get("engraving") or ctx["cost_mode"] in b.get("clip", []),
              **({"person_speaks": True} if all_clips and b.get("talk") else {}), "optional": bool(b.get("optional"))} for b in template["beats"]]
    product = {"product_id": p["id"], "name": p["name"], "german_word": facts["word"] or p["name"], "facts": catalog.describe(p),
               "size_mm": p["size_mm"], "handling": p["handling"], "engrave_surface": p["engrave_surface"], "engrave_look": p["engrave_look"],
               "fits_most_watches": p["fits_most_watches"], "apple_watch": p["apple_watch"], "custom_allowed": p["custom_allowed"],
               "engraving_limit": f"{p['engraving_lines']} lines x {p['engraving_max_chars']} characters"}
    parts = {"chosen_variant": {**v, "hook_example": spec()["hook_examples"].get(v["hook_type"], "")},
             "template": {"for": template["for"], "words_in_total": template["words_total"], "every_shot_is_a_clip": all_clips, "beats": beats},
             "cast": {"cast_id": c["id"], "kind": c["kind"], "people": {x["key"]: x["description"] for x in c["people"]}},
             "product": product, "footage": ctx["footage"], "do_not_reuse": ctx["recent"]}
    text = [ai.outside(json.dumps(x, ensure_ascii=False), name) for name, x in parts.items()]
    if ctx.get("wish"):
        text.append(ai.outside(ctx["wish"], "special_wish"))
    return "\n".join(text) + "\nPlan one new video."


# The hook text is edited as one line: *big* and _italic_, the rest is small.
MARK = {"big": "*", "italic": "_", "small": ""}
MARKED = re.compile(r"\*([^*]+)\*|_([^_]+)_|([^*_]+)")


def hook_line(words: list[dict]) -> str:
    return " ".join(f"{MARK[w['weight']]}{w['text']}{MARK[w['weight']]}" for w in words)


def hook_words(line: str) -> list[dict]:
    found = [(m[1] or m[2] or m[3], "big" if m[1] else "italic" if m[2] else "small") for m in MARKED.finditer(line)]
    return [{"text": " ".join(text.split()), "weight": weight} for text, weight in found if text.strip()]


def plan_fields(p: dict) -> list[dict]:
    fields = [dict(key="title", label="Title", value=p["title"]),
              dict(key="hook", label="Hook text on screen: *big words*, _italic words_, the rest is small", value=hook_line(p["hook_words"])),
              dict(key="engraving.line1", label="Engraving line 1", value=p["engraving"]["line1"]),
              dict(key="engraving.line2", label="Engraving line 2 (may be empty)", value=p["engraving"]["line2"], optional=True)]
    for b in p["beats"]:
        fields.append(dict(key=f"{b['id']}.vo", label=f"{b['id']} {b['role']}: voiceover (German)", value=b["vo"], group=b["id"]))
        for s in b["shots"]:
            who = ", ".join(x["role"] for x in s["people"]) or "nobody"
            about = f"{s['id']} {s['source'].replace('_', ' ')}, {s['location']}, {who}"
            fields.append(dict(key=f"{s['id']}.image_prompt", label=f"{about}: what it shows (English)", value=s["image_prompt"], long=True,
                               group=b["id"]))
            if s["source"] == "ai_clip":
                fields.append(dict(key=f"{s['id']}.motion", label=f"{s['id']} motion (English)", value=s.get("motion", ""), long=True, group=b["id"]))
            else:
                fields.append(dict(key=f"{s['id']}.zoom", label=f"{s['id']} movement", value=s["zoom"], options=list(rules.ZOOMS), group=b["id"]))
    return [*fields, dict(key="slogan", label="Slogan on the end card (German)", value=p["end_card"]["slogan"]),
            dict(key="music_mood", label="Music mood", value=p["music_mood"], options=list(music.MOODS)),
            dict(key="caption", label="TikTok caption (German)", value=p["caption"], long=True)]


def apply(p: dict, values: dict) -> dict:
    out = copy.deepcopy(p)
    beats, shots = {b["id"]: b for b in out["beats"]}, {s["id"]: s for _, s in rules.shots(out)}
    for f in plan_fields(p):  # only the fields that were on the screen
        if (key := f["key"]) not in values:
            continue
        head, _, field = key.partition(".")
        if key == "hook":
            out["hook_words"] = hook_words(values[key])
        elif key == "slogan":
            out["end_card"]["slogan"] = values[key]
        elif not field:
            out[key] = values[key]
        else:
            (out["engraving"] if head == "engraving" else beats.get(head) or shots[head])[field] = values[key]
    return out


def storyboard(p: dict) -> str:
    """The plan in a few lines, for the approval."""
    rows = []
    for row, b in zip(rules.lengths(p, spec()), p["beats"]):
        parts = [f"{s['id']} {s['source'].replace('_', ' ')}" + (" (still missing)" if any(m["for_shot"] == s["id"] for m in p["missing_footage"]) else "")
                 for s in b["shots"]]
        rows.append(f"{b['id']} {b['role']}, {row['seconds']:.1f} s: {', '.join(parts)}")
    looks = [f"{c['role']} in {where}: {what}" for c in p["bible"]["cast"] for where, what in c["looks"].items()]
    return "\n".join([*rows, "Clothes: " + "; ".join(looks) if looks else "No people in this plan."])


async def ok_plan(ctx, t):
    p = ctx["plan"]
    length = rules.total_seconds(rules.lengths(p, spec()), spec())
    return {"context": f"{spec()['templates'][p['template']]['label']} for {ctx['product']['name']}, about {length:.0f} s, cost mode {ctx['cost_mode']}.\n"
                       f"{storyboard(p)}\nNext: one picture per place" + ("." if config.live_media() else ", free placeholders."),
            "warnings": [f"Must fix: {x}" for x in ctx["plan_errors"]]
                        + [f"Look at {c['shot_id']}: {c['problem']} {c['fix']}" for c in ctx["critic"]["open"]]
                        + [f"Changed by the critic, {c['shot_id']}: {c['problem']} {c['fix']}" for c in ctx["critic"]["changes"]]
                        + [f"To film for {m['for_shot']} ({m['seconds']:g} s): {m['what']}" for m in p["missing_footage"]] + ctx["plan_notes"] + ctx["plan_warnings"],
            "redo": {"step": "plan", "label": "New plan"}, "fields": plan_fields(p)}


def edited(ctx: dict, values: dict) -> dict:
    return rules.normalize(apply(ctx["plan"], values), spec(), ctx["variant"], ctx["cost_mode"])


def check_plan(ctx, values) -> list[str]:
    return problems(ctx, edited(ctx, values), None)[0]


# ---- 5 places ----
def needs_ai(ctx: dict, s: dict) -> bool:
    """Whether an AI picture is made: also in place of a real shot that is still missing, but only in a paid video."""
    return not s["source"].startswith("real_") or (config.live_media() and not s.get("footage_id"))


def ai_shots(ctx: dict) -> list[tuple[dict, dict]]:
    return [(b, s) for b, s in rules.shots(ctx["plan"]) if not s["source"].startswith("real_")]


def shows_engraving(ctx: dict, beat: dict, s: dict) -> bool:
    return bool(rules.beat_spec(spec(), ctx["plan"]["template"], beat["role"]).get("engraving")) and s["product_visible"] == "hero"


async def picture(ctx: dict, t, sid: str, role: str, prompt_of, refs: list, check, **placeholder) -> dict:
    """One AI picture, checked and made again once if something is wrong; in a dry run a free placeholder.
    prompt_of(what was wrong with the last try) gives the prompt, check(file) the verdict."""
    tries, live, price = [], config.live_media(), config.CALL_PRICES["image"]
    while True:
        prompt, (name, out) = prompt_of(tries[-1]["fix"] if tries else ""), t.new_file("jpg")
        if live:
            try:
                t.can_spend(price)
            except Blocked:
                if tries:  # no money for the second try: you see the first one with its reason
                    break
                raise
            data = await media.create_image(prompt, [path for _, path in refs])
            t.spent(config.IMAGE_MODEL, price, "image", sid)
            await asyncio.to_thread(media.clean_photo, data, out)
        else:
            await asyncio.to_thread(dryrun.scene_picture, placeholder.get("title", sid), role, out, placeholder.get("engraving"), placeholder.get("note", ""))
        t.keep(name, "picture", prompt, price if live else 0.0, role)
        tries.append({"fix": "", **await check(out), "file": name, "final_prompt": prompt})
        if not tries[-1]["retry"] or len(tries) > spec()["checks"]["new_tries"]:
            break
    best = min(reversed(tries), key=lambda x: (x["retry"], bool(x.get("wrong_text")), sum(level == "bad" for level, _ in x["badges"])))
    flag = f"{best['reason']} Tried {len(tries)} time(s); look at it yourself." if best["retry"] else ""
    return {"file": best["file"], "final_prompt": best["final_prompt"], "refs": [what for what, _ in refs], "approved": False,
            "badges": best["badges"], "flag": flag, "wrong_text": bool(best.get("wrong_text")), "tries": len(tries)}


def PICTURE() -> float:
    return config.CALL_PRICES["image"] + config.CALL_PRICES["vision"]


def badges(made: dict) -> list:
    return [*made.get("badges", []), *([["bad", made["flag"]]] if made.get("flag") else [])]


def thing(ctx: dict) -> str:
    return catalog.CATEGORIES[ctx["product"]["category"]]["english"]


async def make_place(ctx: dict, t, where: str) -> None:
    prompt = realism.location_prompt(ctx["plan"], where)
    ctx["places"][where] = await picture(
        ctx, t, where, "place", lambda fix: prompt + (f" The last try had this mistake, avoid it: {fix}" if fix else ""), [],
        lambda out: qc.check_story(t, where, out, thing=thing(ctx), place=True), title="PLACE", note=where.replace("_", " "))


async def places(ctx, t):
    ctx["plan"] = edited(ctx, ctx.get("edits", {}))
    save_texts(ctx, t)
    needed = list(dict.fromkeys(s["location"] for _, s in ai_shots(ctx)))
    ctx.setdefault("places", {})
    todo = [x for x in needed if x not in ctx["places"]]
    if not needed:
        ctx.setdefault("skip", []).append("ok_places")
        return {"Result": "Every shot is real footage, so no place has to be made."}
    gift.guard(t, ctx, "the pictures of the places", len(todo) * PICTURE())
    for x in todo:
        await make_place(ctx, t, x)
    return {"Result": f"{len(todo)} place(s): one picture each, used for every shot there"}


async def ok_places(ctx, t):
    board = []
    for where, made in ctx["places"].items():
        x = realism.place(ctx["plan"], where)
        board.append({"id": where, "role": f"{x['time']}, {x['light']}", "kind": "picture", "file": made["file"], "approved": made["approved"],
                      "prompt": x["prompt"], "note": "Shots here: " + ", ".join(s["id"] for _, s in ai_shots(ctx) if s["location"] == where),
                      "badges": badges(made), "problem": ctx.get("problems", {}).get(where), "actions": ["approve", "regenerate"]})
    return {"context": "One picture per place, without people. Every shot in this place gets it as a reference, so the room stays the same. "
                       "Change the description and make it again if it does not fit.", "board": board, "fields": [], "warnings": []}


def check_places(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["places"].items() if not x["approved"]]
    return [f"Approve every place first ({', '.join(missing)})."] if missing else []


# ---- 6 voice ----
def allowed_seconds(ctx: dict, beat: dict) -> float:
    return rules.beat_spec(spec(), ctx["plan"]["template"], beat["role"])["max"] - spec()["voice"]["pad_seconds"]


async def shorter(ctx: dict, t, b: dict, seconds: float) -> str | None:
    """Ask the plan model for a shorter version of one line. None if it has none that follows the rules."""
    allowed, old = allowed_seconds(ctx, b), b["vo"]
    t.can_spend(config.CALL_PRICES["idea"])
    facts = {"story": [x["vo"] for x in ctx["plan"]["beats"]], "beat": b["role"], "line": old, "engraving": compliance.engraving_text(ctx["plan"]),
             "spoken_seconds": round(seconds, 1), "allowed_seconds": round(allowed, 1)}
    answer = await t.ai_json(
        "You shorten one line of a German TikTok voiceover. Keep the meaning, the warm spoken tone and the story flow. An engraving that the "
        f"line reads out stays word for word. At most {int(allowed * spec()['voice']['chars_per_second'])} characters, no exclamation marks, no "
        'prices. Key: "vo".', ai.outside(json.dumps(facts, ensure_ascii=False), "line"), kind="idea", scene=b["id"])
    new = " ".join(str(answer.get("vo") or "").split()) if isinstance(answer, dict) else ""
    return new if new and len(new) < len(old) and not new_problems(ctx, t, b, "vo", new) else None


def new_problems(ctx: dict, t, thing_: dict, key: str, text: str) -> list[str]:
    """What would be wrong with the plan if this text of a beat or shot was changed, and was not wrong before."""
    before, old = set(problems(ctx, ctx["plan"], t)[0]), thing_.get(key, "")
    thing_[key] = text
    try:
        return [x for x in problems(ctx, ctx["plan"], t)[0] if x not in before]
    finally:
        thing_[key] = old


async def speak(ctx: dict, t, b: dict, may_shorten: bool = True) -> None:
    rate, (name, out), note = spec()["voice"], t.new_file("wav"), ""
    if config.live_media():
        t.can_spend(config.CALL_PRICES["tts"])
    cost = await tts.speak(b["vo"], out, rate["style"], rate["chars_per_second"])
    if cost:
        t.spent(config.TTS_MODEL, cost, "tts", b["id"])
    seconds, allowed = tts.seconds(out), allowed_seconds(ctx, b)
    if seconds > allowed and may_shorten and config.text_model() and (line := await shorter(ctx, t, b, seconds)):
        b["vo"] = line
        return await speak(ctx, t, b, may_shorten=False)
    if allowed < seconds:
        if seconds > allowed * rate["max_speedup"]:
            note = f"Takes {seconds:.1f} s; the beat allows {allowed:.1f} s, so it runs longer. Shorten the line."
        name, faster = t.new_file("wav")
        await asyncio.to_thread(editor._run, ["-i", str(out), "-filter:a", f"atempo={min(seconds / allowed, rate['max_speedup']):.4f}", str(faster)])
        seconds = tts.seconds(faster)
    ctx["voices"][b["id"]] = {"file": name, "seconds": round(seconds, 3), "note": note}


async def voice(ctx, t):
    ctx.setdefault("voices", {})
    todo = [b for b in ctx["plan"]["beats"] if b["id"] not in ctx["voices"]]
    gift.guard(t, ctx, "the voiceover", len(todo) * config.CALL_PRICES["tts"] + 2 * config.CALL_PRICES["idea"])
    for b in todo:
        await speak(ctx, t, b)
    if not config.live_media():  # the test voice only beeps, there is nothing to listen to
        ctx.setdefault("skip", []).append("ok_voice")
    return {"Result": f"{'Voice' if config.live_media() else 'Test voice (free)'} for {len(ctx['voices'])} beats",
            "Spoken": f"{sum(v['seconds'] for v in ctx['voices'].values()):.1f} s"}


async def ok_voice(ctx, t):
    rows, board = {r["id"]: r["seconds"] for r in rules.lengths(ctx["plan"], spec(), spoken(ctx))}, []
    for b in ctx["plan"]["beats"]:
        v = ctx["voices"][b["id"]]
        speaks = any(rules.speaks(b, s) for _, s in clip_shots(ctx) if s in b["shots"])
        board.append({"id": b["id"], "role": b["role"], "kind": "voice", "audio": v["file"], "text": b["vo"], "seconds": round(rows[b["id"]], 1),
                      "vo_seconds": round(v["seconds"], 1), "badges": [*([["warn", v["note"]]] if v.get("note") else []),
                                 *([["info", "In the video the person says this line. This voice only sets the length."]] if speaks else [])],
                      "problem": ctx.get("problems", {}).get(b["id"]), "actions": ["line"]})
    total, (low, high) = rules.total_seconds(rules.lengths(ctx["plan"], spec(), spoken(ctx)), spec()), spec()["total_seconds"]
    n = len([1 for _, s in rules.shots(ctx["plan"]) if needs_ai(ctx, s)])
    return {"context": f"Listen to every line. Change one and only that line is spoken again. The video will be {total:.1f} s long.\n"
                       f"Next: {n} AI pictures, about {gift.money(n * PICTURE())}. This video so far: {gift.money(t.run_cost())}.",
            "board": board, "fields": [], "warnings": [] if low - .5 <= total <= high + .5 else [f"It should be {low}-{high} s."]}


def spoken(ctx: dict) -> dict[str, float]:
    return {k: v["seconds"] for k, v in ctx["voices"].items()}


# ---- 7 shots ----
def picture_before(ctx: dict, sid: str) -> str | None:
    """The last AI picture before this one in the same place with one of the same people."""
    found, me = None, next(s for _, s in rules.shots(ctx["plan"]) if s["id"] == sid)
    who = {p["role"] for p in me["people"]}
    for _, s in ai_shots(ctx):
        if s["id"] == sid:
            return found
        if s["location"] == me["location"] and who & {p["role"] for p in s["people"]}:
            found = ctx["shots"].get(s["id"], {}).get("file")
    return found


def hero(ctx: dict, t) -> Path | None:
    """A real photo of the product for the end card, or None. Not a close-up of somebody else's engraving."""
    plain = [f for f in real_shots(ctx, t) if f["source"] == "real_photo" and not f["engraving"] and f["kind"] in ("product", "outer", "worn", "buckle", "other")]
    return min(plain, key=lambda f: (f["orientation"] == "landscape", f["kind"] not in ("product", "outer")), default={}).get("path")


async def make_shot(ctx: dict, t, beat: dict, s: dict) -> None:
    base, before, room, sid = t.data_dir("catalog"), picture_before(ctx, s["id"]), ctx["places"].get(s["location"]), s["id"]
    refs = realism.story_references(s, ctx["cast"], ctx["product"], base, config.IMAGE_MAX_REFS, t.file(room["file"]) if room else None,
                                    t.file(before) if before else None)
    engraved, plan_, lessons = shows_engraving(ctx, beat, s), ctx["plan"], t.lessons(role=beat["role"]).get("picture", [])
    lines = [x for x in (plan_["engraving"]["line1"], plan_["engraving"]["line2"]) if x.strip()]
    prompt_of = lambda fix: realism.story_prompt(s, plan_, ctx["cast"], ctx["product"], refs, engraving=engraved, lessons=lessons, fix=fix,  # noqa: E731
                                                 hook=beat["caption_mode"] == "kinetic_hook")
    check = lambda out: qc.check_story(t, sid, out, thing=thing(ctx), size=realism.scale(ctx["product"]), refs=refs, people=bool(s["people"]),  # noqa: E731
                                       product=s["product_visible"] != "none", engraving=plan_ if engraved else None)
    made = await picture(ctx, t, sid, beat["role"], prompt_of, refs, check, engraving=lines if engraved else None, note=s["source"].replace("_", " "))
    if made["wrong_text"] and (photo := hero(ctx, t)):  # better plain words on a real photo than a misspelled engraving
        name, out = t.new_file("jpg")
        await asyncio.to_thread(endcard.written, photo, lines, out)
        t.keep(name, "picture", "The engraving, written on your product photo by the app", 0.0, beat["role"])
        made.update(file=name, flag="", badges=[["warn", f"The AI spelled the engraving wrong {made['tries']} times, so the app wrote it on your product "
                                                         "photo. Film the real engraving, or press Make again."]])
    if s["source"].startswith("real_"):
        made["badges"].insert(0, ["warn", "AI picture in place of your real shot. Better film it."])
    ctx["shots"][sid] = made


async def shots(ctx, t):
    ctx.setdefault("shots", {})
    real, missing = {f["id"]: f for f in real_shots(ctx, t)}, {m["for_shot"] for m in ctx["plan"]["missing_footage"]}
    starts = rules.clip_starts(ctx["plan"], spec(), list(real.values()), spoken(ctx))
    todo = [(b, s) for b, s in rules.shots(ctx["plan"]) if s["id"] not in ctx["shots"]]
    gift.guard(t, ctx, "the pictures", sum(needs_ai(ctx, s) for _, s in todo) * PICTURE())
    for b, s in todo:
        if needs_ai(ctx, s):
            if rules.beat_spec(spec(), ctx["plan"]["template"], b["role"]).get("footage"):
                raise Blocked(f"{s['id']} needs your own clip: {b['role']} is never made with AI. Add it under Real footage on the Catalog page.")
            await make_shot(ctx, t, b, s)
        elif item := real.get(s.get("footage_id")):  # a copy, so the video can still be edited after the original is removed
            name, out = t.new_file("mp4" if item["source"] == "real_clip" else "jpg")
            await asyncio.to_thread(shutil.copyfile, item["path"], out)
            ctx["shots"][s["id"]] = {"file": name, "real": item["id"], "approved": True, "clip_in": starts.get(s["id"], 0.0), "clip_seconds": item["seconds"]}
        else:
            name, out = t.new_file("jpg")
            await asyncio.to_thread(dryrun.scene_picture, s["id"], b["role"], out, None, "TO FILM: " + s["source"].replace("_", " "))
            ctx["shots"][s["id"]] = {"file": name, "missing": True, "approved": True}
    return {"Result": f"{len(ctx['shots'])} shots: {sum('real' in x for x in ctx['shots'].values())} real, {sum('refs' in x for x in ctx['shots'].values())} AI picture(s)",
            "Look at": [f"{k}: {x['flag']}" for k, x in ctx["shots"].items() if x.get("flag")], "To film": sorted(missing)}


def about(ctx: dict, s: dict) -> str:
    """What the bible fixes for this shot, for the owner."""
    props = {p["id"]: p["description"] for p in ctx["plan"]["bible"]["props"]}
    parts = [f"Place: {s['location']}"] + [f"{p['role']}: {realism._look(ctx['plan'], p)}" for p in s["people"]]
    parts += [f"{props[p['id']]}: {p['state']}" for p in s["props"]]
    refs = ctx["shots"][s["id"]].get("refs", [])
    return ". ".join(parts) + (f". References: {', '.join(refs)}" if refs else "")


def shot_seconds(ctx: dict, sid: str) -> float:
    return next(s["seconds"] for row in rules.lengths(ctx["plan"], spec(), spoken(ctx)) for s in row["shots"] if s["id"] == sid)


def clip_latest(ctx: dict, sid: str) -> float:
    """The latest start at which a clip still fills its shot."""
    return round(max(ctx["shots"][sid].get("clip_seconds", 0) - shot_seconds(ctx, sid), 0.0), 2)


async def ok_shots(ctx, t):
    board = []
    for b, s in rules.shots(ctx["plan"]):
        made = ctx["shots"][s["id"]]
        row = {"id": s["id"], "role": b["role"], "kind": "picture", "file": made["file"], "approved": made["approved"], "note": about(ctx, s),
               "problem": ctx.get("problems", {}).get(s["id"]), "actions": []}
        if made.get("missing"):
            row.update(approved=False, badges=[["warn", "Still to film. The test video shows a placeholder."]])
        elif made.get("real"):
            row["badges"] = [["ok", f"Your real shot {made['real']}"]]
            if s["source"] == "real_photo" and rules.every_shot(spec(), ctx["cost_mode"]):
                row["badges"].append(["info", "Becomes a clip in the next step: only the camera moves"])
            if s["source"] == "real_clip":
                row.update(kind="clip", clip_in=made["clip_in"], clip_max=clip_latest(ctx, s["id"]), actions=["clip_set"])
        else:
            row.update(prompt=s["image_prompt"], actions=["approve", "regenerate"], badges=badges(made))
            if s["id"] in [x["id"] for _, x in clip_shots(ctx)]:
                row["badges"].append(["info", f"Becomes a clip in the next step: {s.get('motion') or 'only the camera moves'}"])
        board.append(row)
    clips_, cost = clip_shots(ctx), ""
    if clips_:
        try:
            cost = f"Next: {len(clips_)} AI clip(s), about {gift.money(clips_cost(ctx, t, [s['id'] for _, s in clips_]))}. "
        except ValueError as err:
            cost = f"Next: the AI clips. {err} "
    return {"context": "Approve every AI picture. Clothes, place, objects and references come from the plan and are added to every prompt "
                       "automatically; you only change what happens in the picture. The checks are hints: look at the product, the hands and the "
                       f"engraving yourself.\n{cost}This video so far: {gift.money(t.run_cost())}.", "board": board, "fields": [], "warnings": []}


def check_shots(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["shots"].items() if not x["approved"]]
    return [f"Approve every picture first ({', '.join(missing)})."] if missing else []


# ---- 8 clips ----
VOICE_AT = 0.1  # a line starts this many seconds after its first picture
SPOKEN_NOTE = "The person says this line, with their own voice and lips. Listen that every word is right: {}"


def clip_shots(ctx: dict) -> list[tuple[dict, dict]]:
    """The shots that become an AI clip in this cost mode (it can be changed after a stop)."""
    if rules.every_shot(spec(), ctx["cost_mode"]):
        return [(b, s) for b, s in rules.shots(ctx["plan"]) if s["source"] != "real_clip" or (needs_ai(ctx, s) and config.live_media())]
    return [(b, s) for b, s in rules.shots(ctx["plan"])
            if s["source"] == "ai_clip" and ctx["cost_mode"] in rules.beat_spec(spec(), ctx["plan"]["template"], b["role"]).get("clip", [])]


def find(ctx: dict, sid: str) -> tuple[dict, dict]:
    return next((b, s) for b, s in rules.shots(ctx["plan"]) if s["id"] == sid)


def speaks(ctx: dict, sid: str) -> bool:
    """Whether the person in this clip says the line of the beat, with sound from the clip."""
    return rules.speaks(*find(ctx, sid))


def clip_needs(ctx: dict, sid: str) -> float:
    if not speaks(ctx, sid):
        return shot_seconds(ctx, sid) + spec()["clip"]["default_in"]
    line = ctx["shots"][sid].get("narrator") or ctx["voices"][find(ctx, sid)[0]["id"]]
    return max(shot_seconds(ctx, sid), line["seconds"] + spec()["voice"]["pad_seconds"]) + spec()["clip"]["speak_room"]


def first_frame(ctx: dict, t, sid: str) -> Path:
    """The picture a clip starts with. Your own photo is cut to 9:16 first, so the video model does not invent the missing part."""
    made = ctx["shots"][sid]
    if not made.get("real"):
        return t.file(made["file"])
    if not made.get("frame"):
        name, out = t.new_file("jpg")
        with Image.open(t.file(made["file"])) as im:
            ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (1080, 1920), Image.LANCZOS).save(out, "JPEG", quality=92)
        made["frame"] = name
    return t.file(made["frame"])


def offer(ctx: dict, t, sid: str) -> dict:
    """The price of this clip with the model chosen for it, or for the cost mode."""
    choice = t.video_choice(ctx["cost_mode"])
    sound = speaks(ctx, sid)
    return prices.quote(prices.model(ctx["shots"][sid].get("model") or choice["model"], sound), clip_needs(ctx, sid), choice["resolution"], sound)


def motion(ctx: dict, t, sid: str) -> str:
    """The motion prompt; after a failed check also what was wrong."""
    b, s = find(ctx, sid)
    tries = ctx["shots"][sid].get("clip_tries", [])
    fix = f" The last try had this mistake, avoid it: {tries[-1]['fix']}" if tries and tries[-1].get("fix") else ""
    lessons = t.lessons(role=b["role"]).get("video", [])
    if s["source"] != "ai_clip" and not s["people"]:  # a real photo or the engraving
        return realism.camera_motion(shows_engraving(ctx, b, s)) + fix
    if rules.speaks(b, s):
        return realism.speech_motion(s, b["vo"], lessons) + fix
    safe = s if s["source"] == "ai_clip" else {**s, "motion": rules.CALM_PERSON}
    return realism.story_motion(safe, lessons) + fix


def clips_cost(ctx: dict, t, ids: list[str]) -> float:
    """What these clips cost with their checks. One that was already sent costs nothing more."""
    return sum(config.CALL_PRICES["vision"] + (0 if t.video_sent(first_frame(ctx, t, x), motion(ctx, t, x), o := offer(ctx, t, x),
                                                                                audio=speaks(ctx, x), scene=x)
                                               else o["cost"]) for x in ids)


async def check_clip(ctx: dict, t, s: dict, clip: Path, begin: float) -> dict:
    """Look at the start, the middle and the end of the part that is used."""
    if not config.live_media():
        return await qc.check_clip(t, s["id"], [], thing=thing(ctx))
    refs = catalog.photo_paths(t.data_dir("catalog"), ctx["product"], 2) if s["product_visible"] != "none" else []
    end = min(begin + shot_seconds(ctx, s["id"]), media.probe(clip)[0]) - 0.1
    with tempfile.TemporaryDirectory(prefix="frames-") as tmp:
        frames = [Path(tmp) / f"{i}.jpg" for i in range(3)]
        for at, out in zip((begin, (begin + end) / 2, end), frames):
            await asyncio.to_thread(editor._run, ["-ss", f"{max(at, 0):.2f}", "-i", str(clip), "-frames:v", "1", "-vf", "scale=720:-2", str(out)])
        engraved = shows_engraving(ctx, find(ctx, s["id"])[0], s) and "real" not in ctx["shots"][s["id"]]
        return await qc.check_clip(t, s["id"], [f for f in frames if f.is_file()], thing=thing(ctx), refs=refs, engraving=ctx["plan"] if engraved else None)


async def make_clip(ctx: dict, t, b: dict, s: dict) -> None:
    """One clip, checked and made again once if something is wrong. The tries are kept in the run, so a stop pays for nothing twice."""
    sid, made, sound = s["id"], ctx["shots"][s["id"]], speaks(ctx, s["id"])
    if sound:
        made.setdefault("narrator", ctx["voices"][b["id"]])
    tries = made.setdefault("clip_tries", [])
    while not tries or (tries[-1]["retry"] and len(tries) <= spec()["checks"]["new_tries"]):
        choice, prompt, (name, out) = offer(ctx, t, sid), motion(ctx, t, sid), t.new_file("mp4")
        try:
            info = await t.video(first_frame(ctx, t, sid), prompt, choice, out, audio=sound, scene=sid, free=not config.live_media())
        except Blocked:
            if tries:  # no money for the second try: you see the first one with its reason
                break
            raise
        t.keep(name, "clip", prompt, info["cost"], b["role"])
        begin = min(spec()["clip"]["default_in"], max(choice["seconds"] - shot_seconds(ctx, sid), 0))
        tries.append({"fix": "", "retry": False, "reason": "", "badges": [["warn", "Clip not checked"]], "clip": name, "clip_prompt": prompt, "clip_in": round(begin, 2),
                      "clip_seconds": choice["seconds"], "clip_info": {"model": choice["name"], "seconds": choice["seconds"], "resolution": choice["resolution"], **info}})
        if sound and config.live_media():
            voice_name, wav = t.new_file("wav")
            heard = await asyncio.to_thread(tts.from_clip, out, wav, t.file(made["narrator"]["file"]))
            if heard:
                begin = heard["begin"] - VOICE_AT
                note = "The clip may end before the line does. Listen to the end." if heard["cut"] else ""
                tries[-1].update(clip_in=round(begin, 2), voice={"file": voice_name, "seconds": heard["seconds"], "note": note})
        tries[-1].update(await check_clip(ctx, t, s, out, begin))
        if sound and config.live_media():
            if not tries[-1].get("voice"):
                tries[-1].update(retry=True, reason=f"Nobody speaks in this clip. {tries[-1]['reason']}".strip(),
                                 fix=f"the person did not speak. {tries[-1].get('fix', '')}".strip())
            elif tries[-1]["voice"]["note"]:
                tries[-1]["badges"].append(["warn", tries[-1]["voice"]["note"]])
    best = next((x for x in tries if not x["retry"]), tries[-1])
    flag = f"{best['reason']} Tried {len(tries)} time(s); look at it yourself." if best["retry"] else ""
    made.update({k: best[k] for k in ("clip", "clip_prompt", "clip_in", "clip_seconds", "clip_info")}, clip_ok=False, clip_badges=best["badges"], clip_flag=flag,
                keep_picture=bool(best.get("wrong_text")))
    if made["keep_picture"]:  # better a picture with the right words than a clip with wrong ones
        made.update(clip_flag="", clip_badges=[["warn", f"The engraving changed in the clip {len(tries)} time(s), so the video shows the picture with a slow zoom."]])
    if sound:  # the captions and the length follow what the person really says; without speech the narrator is laid over it
        ctx["voices"][b["id"]] = best.get("voice") or made["narrator"]


async def clips(ctx, t):
    needed = clip_shots(ctx)
    todo = [(b, s) for b, s in needed if not ctx["shots"][s["id"]].get("clip")]
    if not needed:
        ctx.setdefault("skip", []).append("ok_clips")
        return {"Result": "No AI clip in this video. The pictures move slowly instead."}
    gift.guard(t, ctx, f"{len(todo)} AI clip(s)", clips_cost(ctx, t, [s["id"] for _, s in todo]) if config.live_media() else 0)
    for b, s in todo:
        await make_clip(ctx, t, b, s)
    return {"Result": f"{len(todo)} clip(s) made" + ("" if config.live_media() else ", free placeholders"),
            "Look at": [f"{s['id']}: {ctx['shots'][s['id']]['clip_flag']}" for _, s in needed if ctx["shots"][s["id"]].get("clip_flag")]}


async def ok_clips(ctx, t):
    board, choice = [], t.video_choice(ctx["cost_mode"])
    for b, s in clip_shots(ctx):
        made = ctx["shots"][s["id"]]
        board.append({"id": s["id"], "role": b["role"], "kind": "clip", "file": made["file"] if made.get("keep_picture") else made["clip"], "clip_in": made["clip_in"], "clip_max": clip_latest(ctx, s["id"]),
                      "approved": made["clip_ok"], "note": SPOKEN_NOTE.format(b["vo"]) if rules.speaks(b, s) else "",
                      "made": made["clip_info"], "motion": s.get("motion", ""), "badges": [*made["clip_badges"], *([["bad", made["clip_flag"]]] if made["clip_flag"] else [])],
                      "problem": ctx.get("problems", {}).get(s["id"]), "model": made.get("model") or choice["model"],
                      "models": prices.options(clip_needs(ctx, s["id"]), choice["resolution"], rules.speaks(b, s)),
                      "actions": ["approve", "regenerate", *([] if rules.speaks(b, s) or made.get("keep_picture") else ["clip_set"])]})
    return {"context": "Approve each clip and set where it starts. Not good? Make it again, also with another model; the price is next to each model. "
                       f"This video has cost {gift.money(t.run_cost())} so far.", "board": board, "fields": [], "warnings": []}


def check_clips(ctx, values) -> list[str]:
    missing = [s["id"] for _, s in clip_shots(ctx) if not ctx["shots"][s["id"]].get("clip_ok")]
    return [f"Approve every clip first ({', '.join(missing)})."] if missing else []


# ---- the buttons on the boards ----
async def act_approve(ctx, t, item, payload):
    made = (ctx["shots"] if item in ctx.get("shots", {}) else ctx["places"])[item]
    made["clip_ok" if payload.get("what") == "clip" else "approved"] = bool(payload.get("approved", True))


async def act_regenerate(ctx, t, item, payload):
    text = " ".join(str(payload.get("prompt", "")).split())
    if item not in ctx.get("shots", {}):
        where = realism.place(ctx["plan"], item)
        if text and (compliance.QUOTED.search(text) or not 10 <= len(text) <= 400):
            raise ValueError("Describe the place in 10 to 400 characters, without quoted text.")
        gift.guard(t, ctx, "a new picture", PICTURE())
        where["prompt"] = text or where["prompt"]
        return await make_place(ctx, t, item)
    beat, s = next((b, s) for b, s in rules.shots(ctx["plan"]) if s["id"] == item)
    clip = payload.get("what") == "clip"
    key, text = ("motion", " ".join(str(payload.get("motion", "")).split())) if clip else ("image_prompt", text)
    if clip and s["source"] != "ai_clip":  # only the camera moves; the app writes this text
        text = ""
    if text and text != s.get(key):
        if new := new_problems(ctx, t, s, key, text):
            raise ValueError(" ".join(new))
        s[key] = text
    if not clip:
        gift.guard(t, ctx, "a new picture", PICTURE())
        return await make_shot(ctx, t, beat, s)
    made = ctx["shots"][item]
    if payload.get("model"):
        made["model"] = prices.model(str(payload["model"]), speaks(ctx, item))["id"]
    old = made.pop("clip_tries", [])
    try:
        gift.guard(t, ctx, "a new clip", clips_cost(ctx, t, [item]))
        await make_clip(ctx, t, beat, s)
    except BaseException:
        if not made.get("clip_tries"):
            made["clip_tries"] = old
        raise


async def act_line(ctx, t, item, payload):
    b, text = next(b for b in ctx["plan"]["beats"] if b["id"] == item), " ".join(str(payload.get("text", "")).split())
    if not text:
        raise ValueError("The line is empty.")
    if new := new_problems(ctx, t, b, "vo", text):
        raise ValueError(" ".join(new))
    b["vo"] = text
    await speak(ctx, t, b, may_shorten=False)


async def act_clip_set(ctx, t, item, payload):
    ctx["shots"][item]["clip_in"] = round(min(max(float(payload["clip_in"]), 0.0), clip_latest(ctx, item)), 2)


# ---- 9 edit ----
SOUNDS = (".mp3", ".wav", ".m4a", ".ogg", ".flac")


async def end_card(ctx: dict, t) -> dict:
    """The words of the end card and its moving background with your real product photo."""
    card, plan_card = spec()["end_card"], ctx["plan"]["end_card"]
    out = {**card, "line": plan_card["slogan"], "question": card["address"] if plan_card["show_search_bar"] else "", "snow": plan_card["snow"],
           "small": gift.END_LINE if ctx["product"]["category"] == catalog.STRAP else ""}
    name, path = t.new_file("mp4")
    await asyncio.to_thread(endcard.background, hero(ctx, t), out, card["seconds"], path)
    return {**out, "clip": name}


def sound_files(folder: Path, name: str) -> list[Path]:
    """box_lid.mp3, box_lid-2.wav, ... in data/files/<workspace>/sfx/"""
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in SOUNDS and re.fullmatch(rf"{re.escape(name)}([-_ ].*)?", p.stem, re.I))


def effects(ctx: dict, t, starts: dict[str, tuple[float, float]]) -> list[dict]:
    """The sound effects the plan asks for, if you have a file for them. starts: shot -> (start, seconds)."""
    out, folder, known = [], t.data_dir("sfx"), spec()["sound_effects"]
    ctx["no_sound"] = []
    for _, s in rules.shots(ctx["plan"]):
        if (name := s.get("sfx", "none")) not in known:
            continue
        files, (start, seconds), how = sound_files(folder, name), starts[s["id"]], known[name]
        if not files:
            ctx["no_sound"] = sorted({*ctx["no_sound"], name})
        elif how.get("loop") and out and out[-1]["name"] == name and abs(out[-1]["start"] + out[-1]["seconds"] - start) < .02:
            out[-1]["seconds"] += seconds  # it goes on over the cut
        else:
            out.append({"name": name, "file": files[t.run_id % len(files)], "start": start, "seconds": seconds, **how})
    return out


async def assemble(ctx, t):
    p, segs, voices, start, starts = ctx["plan"], [], [], 0.0, {}
    beats, shot = {b["id"]: b for b in p["beats"]}, {s["id"]: s for _, s in rules.shots(p)}
    moving = {s["id"] for _, s in clip_shots(ctx) if not ctx["shots"][s["id"]].get("keep_picture")}
    for row in rules.lengths(p, spec(), spoken(ctx)):
        b = beats[row["id"]]
        voices.append(editor.Voice(start + VOICE_AT, t.file(ctx["voices"][row["id"]]["file"]), b["vo"], b["caption_y"], b["caption_mode"]))
        for s in row["shots"]:
            made = ctx["shots"][s["id"]]
            file = made["clip"] if s["id"] in moving else made["file"]
            if file.endswith(".mp4"):
                segs.append(editor.Segment("clip", t.file(file), s["seconds"], mute=True,
                                           clip_in=made["clip_in"] if speaks(ctx, s["id"]) else min(made["clip_in"], clip_latest(ctx, s["id"]))))
            else:
                segs.append(editor.Segment("still", t.file(file), s["seconds"], zoom=shot[s["id"]].get("zoom", "in")))
            starts[s["id"]] = (start, editor.frames(s["seconds"]) / editor.FPS)
            start += starts[s["id"]][1]
    song = music.pick(t.data_dir("music").parent, p["music_mood"], config.live_media())
    ctx["music"] = song["id"] if song else ""
    ctx["video"], out = t.new_file("mp4")
    card = await end_card(ctx, t)
    info = await asyncio.to_thread(editor.build, segs, voices, out, hook=rules.hook_text(p), captions={**spec()["captions"], "label": gift.LABEL},
                                   card=card, audio=spec()["audio"], music=song, ambience=gift.ambience(ctx, t), hook_words=p["hook_words"],
                                   effects=effects(ctx, t, starts))
    ctx["length"], version = info["seconds"], t.save_timeline(info["timeline"], ctx["video"])
    if song:
        await asyncio.to_thread(music.without, info["timeline"], out.parent, out, out.parent / "videos" / str(t.run_id) / f"v{version:04d}-nomusic.mp4")
    t.keep(ctx["video"], "video", f"Engraving: {compliance.engraving_text(p)}\nHook: {rules.hook_text(p)}\n"
           + "\n".join(f"{b['id']} {b['role']}: {b['vo']}" for b in p["beats"]))
    return {"Result": "Video edited" if config.live_media() else "Test video edited", "Length": f"{ctx['length']:.1f} s", "file": ctx["video"]}


async def ok_video(ctx, t):
    low, high = spec()["total_seconds"]
    warn = [] if low - 0.5 <= ctx["length"] <= high + 0.5 else [f"The video is {ctx['length']:.1f} s long; it should be {low}-{high} s."]
    if not ctx["music"]:
        warn.append(f"No music: the library has no kept track with the mood {ctx['plan']['music_mood']}.")
    if ctx.get("no_sound"):
        warn.append(f"No sound file for: {', '.join(ctx['no_sound'])}. Put for example {ctx['no_sound'][0]}.mp3 into the folder sfx of this workspace's files.")
    text = f"Watch it once with sound. This video cost {gift.money(t.run_cost())}." if config.live_media() else \
        "A free test video: check the story, the order of the shots and the timing. Do not post it."
    return {"context": text, "file": ctx["video"], "can_edit": True, "warnings": warn, "fields": [dict(key="caption", label="TikTok caption", value=ctx["plan"]["caption"], long=True)]}


async def ready(ctx, t):
    if not config.live_media():
        return {"Result": "Test finished. Placeholder videos do not go to the outbox; you find it on the Videos page.", "file": ctx["video"]}
    t.outbox("TikTok video", ctx["plan"]["title"], ctx["edits"]["caption"], ctx["video"])
    if ctx["music"]:
        try:
            music.used(t.data_dir("music").parent, ctx["music"])
        except LookupError:  # the track was deleted after the video was made
            pass
    return {"Result": "In the outbox", "Remember": "Switch on the AI label in TikTok when you post. Then enter the numbers on the Experiments page.", "file": ctx["video"]}


# ---- how a run starts ----
def from_text(wish, t):
    return {"cost_mode": spec()["default_cost_mode"], "wish": wish}


def form(t) -> dict:
    """What the start form and the page "Video maker" offer: the products, and every story as a type of ad."""
    products, types = usable(t), []
    for key in spec()["variants"]["template"]:
        x = spec()["templates"][key]
        try:
            cost = estimate(t, spec()["default_cost_mode"], key)
        except ValueError:  # the chosen video model is not offered any more
            cost = None
        types.append({"id": key, "label": f"UGC: {x['label']}", "about": x["for"][0].upper() + x["for"][1:] + ". A person talks to the camera, 25-35 s."
                      + (" Paid videos need your own clip of the laser." if x.get("needs_footage") else ""),
                      "cost": cost, "set": {"template": key}, "ask": ["cost_mode", "wish"],
                      "products": [[p["id"], p["name"]] for p in products if p["category"] in x["categories"]]})
    return {"options": {"product_id": [["", "next in turn"], *([p["id"], p["name"]] for p in products)]}, "ad_types": types}


def make_bot(style) -> dict:
    global STYLE
    STYLE = style
    b, modes, names = style.spec["bot"], list(style.spec["cost_modes"]), style.spec["variants"]["template"]
    nodes = [node("brief", "Catalog and cast", "data", 0, 0, "Checks that there is a product and an approved cast."),
             node("pick", "Next experiment", "rule", 1, 0, "Picks story template, angle, hook, tone, occasion, cast and product."),
             node("ok_variant", "Experiment OK?", "human", 2, 0, "You can change every choice. Nothing is paid yet."),
             node("plan", "Plan", "ai", 3, 0, "Plans every beat and shot: people, clothes, places, objects, real footage. Checked against the rules."),
             node("critic", "Critic", "ai", 4, 0, "Rewrites shots that AI gets wrong: buckling, pouring, handing over, floating objects."),
             node("ok_plan", "Is the plan good?", "human", 5, 0, "You edit any text and see what the critic changed and what you still have to film."),
             node("places", "Places", "ai", 6, 0, "One picture per place, without people."),
             node("ok_places", "Places OK?", "human", 7, 0, "You approve or remake each place."),
             node("voice", "Voiceover", "ai", 8, 0, "One German line per beat. It sets the length of every shot."),
             node("ok_voice", "Voice OK?", "human", 9, 0, "You listen and change single lines. Skipped in a dry run."),
             node("shots", "Shots", "ai", 10, 0, "Your real clips and photos; pictures for the rest, each checked and made again once if needed."),
             node("ok_shots", "Shots OK?", "human", 11, 0, "You approve each picture and choose where your clips start."),
             node("clips", "AI clips", "ai", 12, 0, "Turns the pictures into real video clips: all of them, or 0-2, depending on the cost mode. Three frames of each are checked."),
             node("ok_clips", "Clips OK?", "human", 13, 0, "You approve each clip and set where it starts."),
             node("assemble", "Edit", "rule", 14, 0, "1080x1920, moving hook, captions, label, end card, sounds, music. Free."),
             node("ok_video", "Video OK?", "human", 15, 0, "You watch the story and the timing."),
             node("ready", "Done", "out", 16, 0, "Test videos stay on the Videos page; paid ones go to the outbox.")]
    return dict(
        id=b["id"], name=b["name"], job=b["job"], words=b["words"], allow=["ai", "media", "profile", "products", "outbox"],
        defaults={"budget": 50.0, "every_days": 0}, can_repeat=True,
        inputs=[dict(key="template", label="Story template", type="select", options=["next in turn", *names]),
                dict(key="product_id", label="Product", type="select", options=[], optional=True),
                dict(key="cost_mode", label="Cost mode", type="select", options=sorted(modes, key=lambda m: m != style.spec["default_cost_mode"])),
                dict(key="wish", label="Special wish (optional)", type="line", optional=True)],
        title=lambda i, store: f"UGC story ({i.get('cost_mode', '')})", from_text=from_text,
        nodes=nodes, edges=[f"{a['id']}>{z['id']}" for a, z in zip(nodes, nodes[1:])],
        steps=dict(brief=brief, pick=pick, ok_variant=ok_variant, plan=plan, critic=critic_step, ok_plan=ok_plan, places=places,
                   ok_places=ok_places, voice=voice, ok_voice=ok_voice, shots=shots, ok_shots=ok_shots, clips=clips, ok_clips=ok_clips, assemble=assemble,
                   ok_video=ok_video, ready=ready),
        validate=dict(ok_variant=check_variant, ok_plan=check_plan, ok_places=check_places, ok_shots=check_shots, ok_clips=check_clips,
                      ok_video=gift.check_video),
        actions=dict(approve=act_approve, regenerate=act_regenerate, clip_set=act_clip_set, line=act_line), estimate=estimate, form=form,
        model_slots=[m for m in modes if rules.every_shot(style.spec, m) or any(m in b.get("clip", []) for x in style.spec["templates"].values() for b in x["beats"])], retry_settable={"cost_mode": modes})
