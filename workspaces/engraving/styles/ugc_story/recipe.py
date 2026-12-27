"""ugc_story: a 25-35 s story ad for any product, built from the templates in style.yaml.

Steps: brief > pick experiment > YOU (variant) > plan > critic > YOU (plan) > places > YOU (places) > voice > shots >
YOU (shots) > edit > YOU (video). Phases 1-3 of 5: plan, critic, your own footage, and the bible that keeps people, clothes,
places and objects the same. Voice and AI pictures are still free placeholders; AI clips are shown as moving pictures. While style.yaml says dry_run_only, the bot stops before anything could be paid.
rules.py holds the checks of the plan."""
import asyncio
import copy
import json
import re
import shutil

from app import ai, config, dryrun, editor, media, music, tts
from app.bots import node
from app.flows import Blocked
from workspaces.engraving import catalog, compliance, critic, experiments, footage, realism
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


# ---- 1 brief and 2 pick ----
async def brief(ctx, t):
    if spec().get("dry_run_only") and paid():
        raise Blocked("The UGC story is still being built and only makes free test videos. Set DRY_RUN=1 to try it. Nothing was paid.")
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
    ctx["variant"], ctx["why"] = experiments.pick(chosen, t.videos(), gift.casts(t), usable(t))
    if paid() and chosen["templates"][ctx["variant"]["template"]].get("needs_footage") and ctx["variant"]["product_id"] not in laser:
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
    return {"context": f"{ctx['why']}\nChange anything before the plan is written.\n{about}\nLater, a paid video in {ctx['cost_mode']} mode will "
                       f"cost about {gift.money(spec()['cost_modes'][ctx['cost_mode']]['estimate'])}. This version is a free test.",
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
    for old in ("places", "shots", "voices"):  # a new plan starts from scratch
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
    beats = [{"role": b["role"], "seconds": f"{b['min']}-{b['max']}", "job": b["job"], "shots": f"{b['shots'][0]}-{b['shots'][1]}",
              "people_allowed": b["people"], "product": b["product"], "sources_allowed": b.get("source", ["real_photo", "real_clip", "ai_still"]),
              "ai_clip_allowed": ctx["cost_mode"] in b.get("clip", []), "optional": bool(b.get("optional"))} for b in template["beats"]]
    product = {"product_id": p["id"], "name": p["name"], "german_word": facts["word"] or p["name"], "facts": catalog.describe(p),
               "size_mm": p["size_mm"], "handling": p["handling"], "engrave_surface": p["engrave_surface"], "engrave_look": p["engrave_look"],
               "fits_most_watches": p["fits_most_watches"], "apple_watch": p["apple_watch"], "custom_allowed": p["custom_allowed"],
               "engraving_limit": f"{p['engraving_lines']} lines x {p['engraving_max_chars']} characters"}
    parts = {"chosen_variant": {**v, "hook_example": spec()["hook_examples"].get(v["hook_type"], "")},
             "template": {"for": template["for"], "words_in_total": template["words_total"], "beats": beats},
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
                       f"{storyboard(p)}\nNext: one picture per place, free placeholders in this version.",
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
def ai_shots(ctx: dict) -> list[tuple[dict, dict]]:
    return [(b, s) for b, s in rules.shots(ctx["plan"]) if not s["source"].startswith("real_")]


def shows_engraving(ctx: dict, beat: dict, s: dict) -> bool:
    return bool(rules.beat_spec(spec(), ctx["plan"]["template"], beat["role"]).get("engraving")) and s["product_visible"] == "hero"


async def picture(ctx: dict, t, sid: str, role: str, prompt: str, refs: list, **placeholder) -> dict:
    """One AI picture; in a dry run a free placeholder."""
    name, out = t.new_file("jpg")
    if config.live_media():
        t.can_spend(config.CALL_PRICES["image"])
        data = await media.create_image(prompt, [path for _, path in refs])
        t.spent(config.IMAGE_MODEL, config.CALL_PRICES["image"], "image", sid)
        await asyncio.to_thread(media.clean_photo, data, out)
    else:
        await asyncio.to_thread(dryrun.scene_picture, placeholder.get("title", sid), role, out, placeholder.get("engraving"), placeholder.get("note", ""))
    t.keep(name, "picture", prompt, config.CALL_PRICES["image"] if config.live_media() else 0.0, role)
    return {"file": name, "final_prompt": prompt, "refs": [what for what, _ in refs], "approved": False}


async def make_place(ctx: dict, t, where: str) -> None:
    prompt = realism.location_prompt(ctx["plan"], where)
    ctx["places"][where] = await picture(ctx, t, where, "place", prompt, [], title="PLACE", note=where.replace("_", " "))


async def places(ctx, t):
    ctx["plan"] = edited(ctx, ctx.get("edits", {}))
    save_texts(ctx, t)
    needed = list(dict.fromkeys(s["location"] for _, s in ai_shots(ctx)))
    ctx.setdefault("places", {})
    todo = [x for x in needed if x not in ctx["places"]]
    if not needed:
        ctx.setdefault("skip", []).append("ok_places")
        return {"Result": "Every shot is real footage, so no place has to be made."}
    gift.guard(t, ctx, "the pictures of the places", len(todo) * config.CALL_PRICES["image"])
    for x in todo:
        await make_place(ctx, t, x)
    return {"Result": f"{len(todo)} place(s): one picture each, used for every shot there"}


async def ok_places(ctx, t):
    board = []
    for where, made in ctx["places"].items():
        x = realism.place(ctx["plan"], where)
        board.append({"id": where, "role": f"{x['time']}, {x['light']}", "kind": "picture", "file": made["file"], "approved": made["approved"],
                      "prompt": x["prompt"], "note": "Shots here: " + ", ".join(s["id"] for _, s in ai_shots(ctx) if s["location"] == where),
                      "problem": ctx.get("problems", {}).get(where), "actions": ["approve", "regenerate"]})
    return {"context": "One picture per place, without people. Every shot in this place gets it as a reference, so the room stays the same. "
                       "Change the description and make it again if it does not fit.", "board": board, "fields": [], "warnings": []}


def check_places(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["places"].items() if not x["approved"]]
    return [f"Approve every place first ({', '.join(missing)})."] if missing else []


# ---- 6 voice ----
def allowed_seconds(ctx: dict, beat: dict) -> float:
    return rules.beat_spec(spec(), ctx["plan"]["template"], beat["role"])["max"] - spec()["voice"]["pad_seconds"]


async def voice(ctx, t):
    rate, ctx["voices"] = spec()["voice"], {}
    for b in ctx["plan"]["beats"]:
        name, out = t.new_file("wav")
        await asyncio.to_thread(tts.stub, b["vo"], out, rate["chars_per_second"])
        seconds, allowed = tts.seconds(out), allowed_seconds(ctx, b)
        if allowed < seconds:
            name, faster = t.new_file("wav")
            await asyncio.to_thread(editor._run, ["-i", str(out), "-filter:a", f"atempo={min(seconds / allowed, rate['max_speedup']):.4f}", str(faster)])
            seconds = tts.seconds(faster)
        ctx["voices"][b["id"]] = {"file": name, "seconds": round(seconds, 3)}
    return {"Result": f"Test voice for {len(ctx['voices'])} beats (free)", "Spoken": f"{sum(v['seconds'] for v in ctx['voices'].values()):.1f} s"}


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


async def make_shot(ctx: dict, t, beat: dict, s: dict) -> None:
    base, before, room = t.data_dir("catalog"), picture_before(ctx, s["id"]), ctx["places"].get(s["location"])
    refs = realism.story_references(s, ctx["cast"], ctx["product"], base, config.IMAGE_MAX_REFS, t.file(room["file"]) if room else None,
                                    t.file(before) if before else None)
    engraved, plan_ = shows_engraving(ctx, beat, s), ctx["plan"]
    prompt = realism.story_prompt(s, plan_, ctx["cast"], ctx["product"], refs, engraving=engraved, lessons=t.lessons(role=beat["role"]).get("picture", []))
    lines = [x for x in (plan_["engraving"]["line1"], plan_["engraving"]["line2"]) if x.strip()]
    ctx["shots"][s["id"]] = await picture(ctx, t, s["id"], beat["role"], prompt, refs, engraving=lines if engraved else None,
                                          note=s["source"].replace("_", " "))


async def shots(ctx, t):
    ctx.setdefault("shots", {})
    real, missing = {f["id"]: f for f in real_shots(ctx, t)}, {m["for_shot"] for m in ctx["plan"]["missing_footage"]}
    starts = rules.clip_starts(ctx["plan"], spec(), list(real.values()), spoken(ctx))
    todo = [(b, s) for b, s in rules.shots(ctx["plan"]) if s["id"] not in ctx["shots"]]
    gift.guard(t, ctx, "the pictures", sum(not s["source"].startswith("real_") for _, s in todo) * config.CALL_PRICES["image"])
    for b, s in todo:
        if not s["source"].startswith("real_"):
            await make_shot(ctx, t, b, s)
        elif item := real.get(s.get("footage_id")):  # a copy, so the video can still be edited after the original is removed
            name, out = t.new_file("mp4" if item["source"] == "real_clip" else "jpg")
            await asyncio.to_thread(shutil.copyfile, item["path"], out)
            ctx["shots"][s["id"]] = {"file": name, "real": item["id"], "approved": True, "clip_in": starts.get(s["id"], 0.0), "clip_seconds": item["seconds"]}
        else:
            name, out = t.new_file("jpg")
            await asyncio.to_thread(dryrun.scene_picture, s["id"], b["role"], out, None, "TO FILM: " + s["source"].replace("_", " "))
            ctx["shots"][s["id"]] = {"file": name, "missing": True, "approved": True}
    return {"Result": f"{len(ctx['shots'])} shots: {sum('real' in x for x in ctx['shots'].values())} real, {len(ai_shots(ctx))} AI picture(s)",
            "To film": sorted(missing)}


def about(ctx: dict, s: dict) -> str:
    """What the bible fixes for this shot, for the owner."""
    props = {p["id"]: p["description"] for p in ctx["plan"]["bible"]["props"]}
    parts = [f"Place: {s['location']}"] + [f"{p['role']}: {realism._look(ctx['plan'], p)}" for p in s["people"]]
    parts += [f"{props[p['id']]}: {p['state']}" for p in s["props"]]
    refs = ctx["shots"][s["id"]].get("refs", [])
    return ". ".join(parts) + (f". References: {', '.join(refs)}" if refs else "")


def clip_latest(ctx: dict, sid: str) -> float:
    length = next(s["seconds"] for row in rules.lengths(ctx["plan"], spec(), spoken(ctx)) for s in row["shots"] if s["id"] == sid)
    return round(max(ctx["shots"][sid].get("clip_seconds", 0) - length, 0.0), 2)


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
            if s["source"] == "real_clip":
                row.update(kind="clip", clip_in=made["clip_in"], clip_max=clip_latest(ctx, s["id"]), actions=["clip_set"])
        else:
            row.update(prompt=s["image_prompt"], actions=["approve", "regenerate"])
            if s["source"] == "ai_clip":
                row["badges"] = [["info", f"Becomes a clip later: {s.get('motion', '')}"]]
        board.append(row)
    return {"context": "Approve every AI picture. Clothes, place, objects and references come from the plan and are added to every prompt "
                       "automatically; you only change what happens in the picture.", "board": board, "fields": [], "warnings": []}


def check_shots(ctx, values) -> list[str]:
    missing = [k for k, x in ctx["shots"].items() if not x["approved"]]
    return [f"Approve every picture first ({', '.join(missing)})."] if missing else []


# ---- the buttons on the two boards ----
async def act_approve(ctx, t, item, payload):
    (ctx["shots"] if item in ctx.get("shots", {}) else ctx["places"])[item]["approved"] = bool(payload.get("approved", True))


async def act_regenerate(ctx, t, item, payload):
    text = " ".join(str(payload.get("prompt", "")).split())
    if item not in ctx.get("shots", {}):
        where = realism.place(ctx["plan"], item)
        if text and (compliance.QUOTED.search(text) or not 10 <= len(text) <= 400):
            raise ValueError("Describe the place in 10 to 400 characters, without quoted text.")
        gift.guard(t, ctx, "a new picture", config.CALL_PRICES["image"])
        where["prompt"] = text or where["prompt"]
        return await make_place(ctx, t, item)
    beat, s = next((b, s) for b, s in rules.shots(ctx["plan"]) if s["id"] == item)
    old = s["image_prompt"]
    if text and text != old:
        before = set(problems(ctx, ctx["plan"], t)[0])
        s["image_prompt"] = text
        if new := [x for x in problems(ctx, ctx["plan"], t)[0] if x not in before]:
            s["image_prompt"] = old
            raise ValueError(" ".join(new))
    gift.guard(t, ctx, "a new picture", config.CALL_PRICES["image"])
    await make_shot(ctx, t, beat, s)


async def act_clip_set(ctx, t, item, payload):
    ctx["shots"][item]["clip_in"] = round(min(max(float(payload["clip_in"]), 0.0), clip_latest(ctx, item)), 2)


# ---- 8 edit ----
def end_card(ctx: dict) -> dict:
    card, plan_card = spec()["end_card"], ctx["plan"]["end_card"]
    return {**card, "line": plan_card["slogan"], "question": card["address"] if plan_card["show_search_bar"] else "",
            "small": gift.END_LINE if ctx["product"]["category"] == catalog.STRAP else ""}


async def assemble(ctx, t):
    p, segs, voices, start = ctx["plan"], [], [], 0.0
    beats, shot = {b["id"]: b for b in p["beats"]}, {s["id"]: s for _, s in rules.shots(p)}
    for row in rules.lengths(p, spec(), spoken(ctx)):
        voices.append(editor.Voice(start + 0.1, t.file(ctx["voices"][row["id"]]["file"]), beats[row["id"]]["vo"], beats[row["id"]]["caption_y"]))
        for s in row["shots"]:
            made = ctx["shots"][s["id"]]
            if made["file"].endswith(".mp4"):
                segs.append(editor.Segment("clip", t.file(made["file"]), s["seconds"], clip_in=made["clip_in"], mute=True))
            else:
                segs.append(editor.Segment("still", t.file(made["file"]), s["seconds"], zoom=shot[s["id"]].get("zoom", "in")))
            start += editor.frames(s["seconds"]) / editor.FPS
    song = music.pick(t.data_dir("music").parent, p["music_mood"], config.live_media())
    ctx["music"] = song["id"] if song else ""
    ctx["video"], out = t.new_file("mp4")
    info = await asyncio.to_thread(editor.build, segs, voices, out, hook=rules.hook_text(p), captions={**spec()["captions"], "label": gift.LABEL},
                                   card=end_card(ctx), audio=spec()["audio"], music=song)
    ctx["length"], version = info["seconds"], t.save_timeline(info["timeline"], ctx["video"])
    if song:
        await asyncio.to_thread(music.without, info["timeline"], out.parent, out, out.parent / "videos" / str(t.run_id) / f"v{version:04d}-nomusic.mp4")
    t.keep(ctx["video"], "video", f"Engraving: {compliance.engraving_text(p)}\nHook: {rules.hook_text(p)}\n"
           + "\n".join(f"{b['id']} {b['role']}: {b['vo']}" for b in p["beats"]))
    return {"Result": "Test video edited", "Length": f"{ctx['length']:.1f} s", "file": ctx["video"]}


async def ok_video(ctx, t):
    low, high = spec()["total_seconds"]
    warn = [] if low - 0.5 <= ctx["length"] <= high + 0.5 else [f"The video is {ctx['length']:.1f} s long; it should be {low}-{high} s."]
    if not ctx["music"]:
        warn.append(f"No music: the library has no kept track with the mood {ctx['plan']['music_mood']}.")
    return {"context": "A free test video: check the story, the order of the shots and the timing. Do not post it.", "file": ctx["video"],
            "warnings": warn, "fields": [dict(key="caption", label="TikTok caption", value=ctx["plan"]["caption"], long=True)]}


async def ready(ctx, t):
    return {"Result": "Test finished. Placeholder videos do not go to the outbox; you find it on the Videos page.", "file": ctx["video"]}


# ---- how a run starts ----
def from_text(wish, t):
    return {"cost_mode": t.video_settings().get("cost_mode") or spec()["default_cost_mode"], "wish": wish}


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
             node("voice", "Voiceover", "rule", 8, 0, "A free test voice. It sets the length of every shot."),
             node("shots", "Shots", "ai", 9, 0, "Your real clips and photos; pictures for the rest, with fixed clothes, places and objects."),
             node("ok_shots", "Shots OK?", "human", 10, 0, "You approve each picture and choose where your clips start."),
             node("assemble", "Edit", "rule", 11, 0, "1080x1920, captions, hook text, label, end card, music. Free."),
             node("ok_video", "Test video OK?", "human", 12, 0, "You watch the story and the timing."),
             node("ready", "Done", "out", 13, 0, "The test video is on the Videos page.")]
    return dict(
        id=b["id"], name=b["name"], job=b["job"], words=b["words"], allow=["ai", "media", "profile", "products", "outbox"],
        defaults={"budget": 50.0, "every_days": 0}, can_repeat=True,
        inputs=[dict(key="template", label="Story template", type="select", options=["next in turn", *names]),
                dict(key="cost_mode", label="Cost mode", type="select", options=modes),
                dict(key="wish", label="Special wish (optional)", type="line", optional=True)],
        title=lambda i, store: f"UGC story ({i.get('cost_mode', '')})", from_text=from_text,
        nodes=nodes, edges=[f"{a['id']}>{z['id']}" for a, z in zip(nodes, nodes[1:])],
        steps=dict(brief=brief, pick=pick, ok_variant=ok_variant, plan=plan, critic=critic_step, ok_plan=ok_plan, places=places,
                   ok_places=ok_places, voice=voice, shots=shots, ok_shots=ok_shots, assemble=assemble, ok_video=ok_video, ready=ready),
        validate=dict(ok_variant=check_variant, ok_plan=check_plan, ok_places=check_places, ok_shots=check_shots,
                      ok_video=gift.check_video),
        actions=dict(approve=act_approve, regenerate=act_regenerate, clip_set=act_clip_set), retry_settable={"cost_mode": modes})
