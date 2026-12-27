"""story_gift: a 22-30 s gift story in 7 scenes with German voiceover, word-by-word captions and an end card.

Steps: brief > pick experiment > YOU (variant) > idea > YOU (script) > scene pictures + checks > YOU (each picture)
> voiceover + slideshow > YOU (each line) > clips > YOU (each clip, in-point) > edit > YOU (final video) > outbox.
Nothing is paid before you approve the variant; the idea call is the first paid step, clips are
paid only after every picture is approved. Before each paid step the shared video budget is checked.
In dry run (or without keys) the idea is the example from example.json and all media are free placeholders."""
import asyncio
import copy
import json
from pathlib import Path

from app import ai, config, dryrun, editor, media, music, prices, tts
from app.bots import node
from app.flows import Blocked
from workspaces.engraving import catalog, compliance, experiments, qc, realism

LABEL = "Szene nachgestellt"                      # always on screen, enforced here
END_LINE = "Nur das Armband – Uhr nicht enthalten"  # always on the end card, enforced here
STYLE = None                                       # set by make_bot


def spec() -> dict:
    return STYLE.spec


def order() -> list[str]:
    return [s["id"] for s in spec()["scenes"]]


def scene_type(sid: str, mode: str) -> str:
    t = STYLE.scene(sid)["type"]
    return t.get(mode, "still") if isinstance(t, dict) else t


def cold_source(ctx: dict, sid: str) -> str | None:
    """With a cold open, S1 shows the reaction scene."""
    c = spec()["cold_open"]
    return c["source"] if ctx.get("variant", {}).get("hook_type") == "cold_open" and sid == c["scene"] else None


def money(x: float) -> str:
    return f"${x:.2f}"


# ---- the AI clips: which model, how long, what it costs ----
def clip_scenes(ctx: dict) -> list[str]:
    """The scenes that need their own AI clip."""
    return [sid for sid in order() if is_clip(ctx, sid) and not ctx["scenes"][sid].get("source")]


def clip_needs(ctx: dict, sid: str) -> float:
    """Seconds of clip: the scene's length plus the spare start. With a cold open the opening shows a later part of the same clip."""
    rows, cold = {r["id"]: r["seconds"] for r in timeline(ctx)}, spec()["cold_open"]["clip_in"]
    return max([spec()["clip"]["default_in"] + rows[sid],
                *(cold + rows[x] for x in order() if ctx["scenes"][x].get("source") == sid)])


def offer(ctx: dict, t, sid: str) -> dict:
    """The price of this scene's clip with the model chosen for it (or for the cost mode)."""
    choice = t.video_choice(ctx["cost_mode"])
    model = prices.model(ctx["scenes"][sid].get("model") or choice["model"])
    return prices.quote(model, clip_needs(ctx, sid), choice["resolution"])


def model_menu(ctx: dict, t, sid: str) -> dict:
    """The model dropdown of one clip on the board."""
    choice = t.video_choice(ctx["cost_mode"])
    return {"model": ctx["scenes"][sid].get("model") or choice["model"], "models": prices.options(clip_needs(ctx, sid), choice["resolution"])}


def clips_cost(ctx: dict, t, scenes: list[str]) -> float:
    """What these clips cost. One that was already sent costs nothing more."""
    return sum(o["cost"] for sid in scenes if not t.video_sent(t.file(ctx["scenes"][sid]["file"]), motion(ctx, t, sid), o := offer(ctx, t, sid),
                                                               scene=sid))


def estimate(t, mode: str) -> float:
    """A whole video in this cost mode, before the voice decides the exact lengths."""
    total = spec()["cost_modes"][mode]["estimate"]
    longest = [s["max"] + spec()["clip"]["default_in"] for s in spec()["scenes"] if scene_type(s["id"], mode) == "clip"]
    if longest:
        choice = t.video_choice(mode)
        model = prices.model(choice["model"])
        total += sum(prices.quote(model, x, choice["resolution"])["cost"] for x in longest)
    return round(total, 4)


# ---- budget guard ----
def guard(t, ctx: dict, what: str, estimate: float) -> None:
    """Stop before a paid step that would go over the shared video budget, and say what is cheaper."""
    if not config.live_media() and what != "idea":
        return
    if what == "idea" and not config.text_model():
        return
    left = t.video_budget_left()
    if estimate > left:
        cheaper = [m for m in ("lean", "stills_only") if m != ctx.get("cost_mode")]
        raise Blocked(f"The video budget has {money(max(left, 0))} left this month; {what} needs about {money(estimate)}. "
                      f"Switch to {' or '.join(cheaper)} below (stills_only makes no AI clip), raise the video budget on the "
                      "Experiments page, or wait until next month.")


# ---- 1 brief and 2 pick ----
def casts(t) -> list[dict]:
    approved = [c for c in t.casts() if c.get("status") == "approved"]
    return approved or ([] if config.live_media() else catalog.DEMO_CASTS)


def straps(base: Path) -> list[dict]:
    """This story is about a watch strap; the catalog may hold other products too."""
    return catalog.usable(base, config.live_media(), (catalog.STRAP,))


async def brief(ctx, t):
    base = t.data_dir("catalog")
    products, people = straps(base), casts(t)
    if not products:
        raise Blocked("Add a strap with at least 2 real photos to the catalog first (Catalog page), so the video shows "
                      "your real product.")
    if not people:
        raise Blocked("Create and approve a cast first (Catalog page): the same people appear in every scene.")
    warn = []
    if all(p["example"] for p in products):
        warn.append("Only example products are in the catalog. Add your real straps with 2-4 photos each.")
    if people is catalog.DEMO_CASTS:
        warn.append("No approved cast yet, so a demo cast without photos is used (dry run only).")
    ctx["cost_mode"] = ctx.get("cost_mode") if ctx.get("cost_mode") in spec()["cost_modes"] else spec()["default_cost_mode"]
    ctx["brief_warnings"] = warn
    return {"Products": len(products), "Casts": len(people), "Cost mode": ctx["cost_mode"],
            "Dry run": "yes, no paid calls" if not config.live_media() else "no", "Warnings": warn}


async def pick(ctx, t):
    base = t.data_dir("catalog")
    variant, why = experiments.pick(spec(), t.videos(), casts(t), straps(base))
    ctx["variant"], ctx["why"], ctx["picked"] = variant, why, dict(variant)
    t.save_video(**variant, cost_mode=ctx["cost_mode"], chosen_by="scheduler")
    return {"Chosen": ", ".join(f"{k}={v}" for k, v in variant.items()), "Why": why}


VARIANT_FIELDS = (("angle", "Angle"), ("hook_type", "Hook type"), ("engraving_tone", "Engraving tone"), ("occasion", "Occasion"),
                  ("cast_id", "Cast"), ("product_id", "Product"))


def variant_options(ctx, t=None) -> dict[str, list[str]]:
    opts = {k: list(spec()["variants"][k]) for k in ("angle", "hook_type", "engraving_tone", "occasion")}
    opts["cast_id"] = ctx.get("cast_ids") or [ctx["variant"]["cast_id"]]
    opts["product_id"] = ctx.get("product_ids") or [ctx["variant"]["product_id"]]
    opts["cost_mode"] = list(spec()["cost_modes"])
    return opts


async def ok_variant(ctx, t):
    ctx["cast_ids"] = [c["id"] for c in casts(t)]
    ctx["product_ids"] = [p["id"] for p in straps(t.data_dir("catalog"))]
    opts = variant_options(ctx)
    est = estimate(t, ctx["cost_mode"])
    return {"context": f"{ctx['why']}\nChange anything before the idea is written. The idea costs about "
                       f"{money(config.CALL_PRICES['idea'])}; the whole video in {ctx['cost_mode']} mode about {money(est)}. "
                       f"Video budget left this month: {money(t.video_budget_left())}.",
            "warnings": ctx.get("brief_warnings", []),
            "fields": [*(dict(key=k, label=label, value=ctx["variant"][k], options=opts[k]) for k, label in VARIANT_FIELDS),
                       dict(key="cost_mode", label="Cost mode", value=ctx["cost_mode"], options=opts["cost_mode"])]}


def check_variant(ctx, values) -> list[str]:
    opts = variant_options(ctx)
    return [f"{k}: unknown value {values.get(k)!r}." for k in opts if k in values and values[k] not in opts[k]]


# ---- 3 idea ----
def taught(lessons: dict[str, list[str]]) -> str:
    rows = [f"- ({area}) {x}" for area in ("story", "picture", "video") for x in lessons.get(area, [])]
    return ("\n\nLessons from the owner's feedback on earlier story videos. A lesson marked with a scene role applies to that "
            "scene only. Follow every one; they win over the rules above:\n" + "\n".join(rows)) if rows else ""


def compact(i: dict) -> dict:
    s1 = next((s.get("vo", "") for s in i.get("scenes", []) if s.get("id") == "S1"), "")
    s2 = next((s.get("vo", "") for s in i.get("scenes", []) if s.get("id") == "S2"), "")
    return {"title": i.get("title", ""), "engraving": i.get("engraving", {}), "hook_text": i.get("hook_text", ""),
            "scenes": [{"id": "S1", "vo": s1}, {"id": "S2", "vo": s2}]}


def normalize(made: dict, ctx: dict) -> dict:
    """Code wins over the model for what is not creative: the chosen variant, scene ids, roles and types."""
    made = copy.deepcopy(made)
    made.update({k: ctx["variant"][k] for k, _ in VARIANT_FIELDS})
    scenes = made.get("scenes")
    if isinstance(scenes, list) and len(scenes) == len(order()):
        for s, sid in zip(scenes, order()):
            if not isinstance(s, dict):
                continue
            sp = STYLE.scene(sid)
            s.update(id=sid, role=sp["role"], type=scene_type(sid, ctx["cost_mode"]))
            if s["type"] == "still":
                s.setdefault("zoom", sp.get("zoom", "in"))
                if s.get("zoom") not in ("in", "out", "pan_left", "pan_right"):
                    s["zoom"] = sp.get("zoom", "in")
            if s["type"] == "clip" and not s.get("motion"):
                s["motion"] = "Slow, gentle push-in; the person reacts naturally."
    if isinstance(made.get("engraving"), dict):
        made["engraving"].setdefault("line2", "")
    if str(made.get("music_mood")) not in music.MOODS:
        made["music_mood"] = {"funny": "funny", "cheeky_mild": "funny", "romantic": "romantic"}.get(made["engraving_tone"], "warm")
    return made


def problems(ctx: dict, made) -> tuple[list[str], list[str], dict]:
    if not isinstance(made, dict):
        return ["The answer was not a JSON object."], [], {}
    errors = STYLE.validate(made)
    if errors:
        return errors, [], {}
    e, w, too_long = compliance.check(made, spec(), ctx["product"], ctx["variant"], ctx.get("recent_check", []))
    return e, w, too_long


def fixture(ctx: dict) -> dict:
    return json.loads((STYLE.folder / "example.json").read_text(encoding="utf-8"))


async def idea(ctx, t):
    edits = ctx.get("edits", {})
    for k, _ in VARIANT_FIELDS:
        ctx["variant"][k] = edits.get(k, ctx["variant"][k])
    if edits.get("cost_mode") in spec()["cost_modes"]:
        ctx["cost_mode"] = edits["cost_mode"]
    chosen_by = "owner" if any(edits.get(k) not in (None, v) for k, v in ctx.get("picked", {}).items()) else "scheduler"
    t.save_video(**ctx["variant"], cost_mode=ctx["cost_mode"], chosen_by=chosen_by)
    base = t.data_dir("catalog")
    ctx["product"] = catalog.product(base, ctx["variant"]["product_id"])
    ctx["cast"] = next((c for c in casts(t) if c["id"] == ctx["variant"]["cast_id"]), None)
    if not ctx["product"] or not ctx["cast"]:
        raise Blocked("The chosen cast or product is not in the catalog any more. Run the bot again.")
    ctx["recent"] = [compact(i) for i in t.recent("idea", 30)]

    if not config.text_model():  # dry run: the example idea from the brief, so the whole video can be tested for free
        ctx["recent_check"] = []
        made = normalize(fixture(ctx), ctx)
        errors, warnings, _ = problems(ctx, made)
    else:
        guard(t, ctx, "idea", 2 * config.CALL_PRICES["idea"])
        ctx["recent_check"] = ctx["recent"]
        system = STYLE.prompt + taught(t.lessons())
        content = idea_content(ctx, t)
        made = await t.ai_json(system, content)
        made = normalize(made, ctx) if isinstance(made, dict) else made
        errors, warnings, too_long = problems(ctx, made)
        if errors or too_long:  # re-ask once with exactly what is wrong
            fix = errors + [f"{sid} voiceover is too long to say in {allowed:.1f} s; make it shorter (about "
                            f"{int(allowed * spec()['voice']['chars_per_second'])} characters)." for sid, (_, allowed) in too_long.items()]
            again = await t.ai_json(system, content + "\n" + _outside(json.dumps(made, ensure_ascii=False), "your_previous_answer")
                                    + "\n" + _outside("\n".join(fix), "problems_to_fix")
                                    + "\nFix every problem. Keep everything that was fine. Answer with the whole JSON object again.")
            if isinstance(again, dict):
                made = normalize(again, ctx)
                errors, warnings, _ = problems(ctx, made)
        if not isinstance(made, dict):
            raise ValueError("The AI did not answer with a JSON object twice. Press Try this step again.")
    ctx["idea"], ctx["idea_errors"], ctx["idea_warnings"] = made, errors, warnings
    t.save_video(title=made.get("title", ""), engraving=compliance.engraving_text(made), hook_text=made.get("hook_text", ""))
    return {"Title": made.get("title", ""), "Engraving": compliance.engraving_text(made), "Problems": errors, "Warnings": warnings}


_outside = ai.outside


def idea_content(ctx: dict, t) -> str:
    v, p, c = ctx["variant"], ctx["product"], ctx["cast"]
    scene_types = {sid: scene_type(sid, ctx["cost_mode"]) for sid in order()}
    cast = {"cast_id": c["id"], "kind": c["kind"],
            "people": {x["key"]: x["description"] for x in c["people"]}}
    product = {"product_id": p["id"], "name": p["name"], "fit": p["fit"], "fits_most_watches": p["fits_most_watches"],
               "apple_watch": p["apple_watch"], "facts": catalog.describe(p),
               "engraving_limit": f"{p['engraving_lines']} lines x {p['engraving_max_chars']} characters"}
    good = {"final_videos_the_owner_liked": t.liked("video", role="", limit=2),
            **{f"{s['role']}_pictures_the_owner_liked": t.liked("picture", role=s["role"], limit=2) for s in spec()["scenes"]}}
    good = {k: x for k, x in good.items() if x}
    parts = [_outside(json.dumps({**v, "cost_mode": ctx["cost_mode"], "scene_types": scene_types,
                                  "hook_example": spec()["hook_examples"].get(v["hook_type"], "")}, ensure_ascii=False), "chosen_variant"),
             _outside(json.dumps(cast, ensure_ascii=False), "cast"), _outside(json.dumps(product, ensure_ascii=False), "product"),
             _outside(json.dumps(ctx["recent"], ensure_ascii=False), "do_not_reuse")]
    if good:
        parts.append(_outside(json.dumps(good, ensure_ascii=False), "examples_the_owner_liked"))
    if ctx.get("wish"):
        parts.append(_outside(ctx["wish"], "special_wish"))
    return "\n".join(parts) + "\nWrite one new script."


def idea_fields(made: dict) -> list[dict]:
    e = made.get("engraving") or {}
    fields = [dict(key="title", label="Title", value=made.get("title", "")),
              dict(key="hook_text", label="Hook text on screen (German, max 7 words)", value=made.get("hook_text", "")),
              dict(key="engraving.line1", label="Engraving line 1 (max 28 characters)", value=e.get("line1", "")),
              dict(key="engraving.line2", label="Engraving line 2 (may be empty)", value=e.get("line2", ""), optional=True)]
    for s in made.get("scenes", []):
        sid = s["id"]
        fields.append(dict(key=f"{sid}.vo", label=f"{sid} {s['role']}: voiceover (German)", value=s.get("vo", ""), group=sid))
        fields.append(dict(key=f"{sid}.image_prompt", label=f"{sid} picture prompt (English)", value=s.get("image_prompt", ""),
                           long=True, group=sid))
        if s.get("type") == "clip":
            fields.append(dict(key=f"{sid}.motion", label=f"{sid} motion (English)", value=s.get("motion", ""), long=True, group=sid))
        else:
            fields.append(dict(key=f"{sid}.zoom", label=f"{sid} movement", value=s.get("zoom", "in"),
                               options=["in", "out", "pan_left", "pan_right"], group=sid))
    fields.append(dict(key="music_mood", label="Music mood", value=made.get("music_mood", "warm"), options=list(music.MOODS)))
    fields.append(dict(key="caption", label="TikTok caption (German)", value=made.get("caption", ""), long=True))
    return fields


def apply(made: dict, values: dict) -> dict:
    out = copy.deepcopy(made)
    scenes = {s["id"]: s for s in out.get("scenes", [])}
    for key, value in values.items():
        if "." not in key:
            if key in ("title", "hook_text", "caption", "music_mood"):
                out[key] = value
            continue
        head, field = key.split(".", 1)
        if head == "engraving":
            out.setdefault("engraving", {})[field] = value
        elif head in scenes and field in ("vo", "image_prompt", "motion", "zoom"):
            scenes[head][field] = value
    return out


async def ok_idea(ctx, t):
    made, v = ctx["idea"], ctx["variant"]
    summary = (f"Angle {v['angle']}, hook {v['hook_type']}, tone {v['engraving_tone']}, occasion {v['occasion']}, cast "
               f"{v['cast_id']}, product {v['product_id']}, cost mode {ctx['cost_mode']}.\nNext: 7 scene pictures with "
               f"automatic checks, about {money(7 * config.CALL_PRICES['image'] + 14 * config.CALL_PRICES['vision'])}.")
    return {"context": summary, "warnings": [f"Must fix: {x}" for x in ctx["idea_errors"]] + ctx["idea_warnings"],
            "redo": {"step": "idea", "label": "New version"}, "fields": idea_fields(made)}


def check_idea(ctx, values) -> list[str]:
    errors, _, _ = problems(ctx, normalize(apply(ctx["idea"], values), ctx))
    return errors


# ---- 4 pictures ----
def approved_idea(ctx: dict) -> dict:
    keys = {f["key"] for f in idea_fields(ctx["idea"])}
    return normalize(apply(ctx["idea"], {k: v for k, v in ctx.get("edits", {}).items() if k in keys}), ctx)


def scene_of(ctx: dict, sid: str) -> dict:
    return next(s for s in ctx["idea"]["scenes"] if s["id"] == sid)


async def make_image(ctx: dict, t, sid: str) -> None:
    sp, sc = STYLE.scene(sid), ctx["scenes"][sid]
    base, idea_scene = t.data_dir("catalog"), dict(scene_of(ctx, sid))
    idea_scene["image_prompt"] = sc.get("prompt") or idea_scene["image_prompt"]
    lessons = t.lessons(role=sp["role"]).get("picture", [])
    prompt = realism.image_prompt(idea_scene, sp, ctx["idea"], ctx["cast"], ctx["product"], lessons)
    refs = realism.references(sp, ctx["cast"], ctx["product"], base, config.IMAGE_MAX_REFS)
    cost, result = 0.0, None
    for attempt in range(3):  # the first try and at most two automatic retries
        name, out = t.new_file("jpg")
        if config.live_media():
            t.can_spend(config.CALL_PRICES["image"])
            data = await media.create_image(prompt, refs)
            t.spent(config.IMAGE_MODEL, config.CALL_PRICES["image"], "image", sid)
            cost += config.CALL_PRICES["image"]
            await asyncio.to_thread(media.clean_photo, data, out)
        else:
            lines = [x for x in (ctx["idea"]["engraving"]["line1"], ctx["idea"]["engraving"]["line2"]) if x] if sp.get("text") else None
            await asyncio.to_thread(dryrun.scene_picture, sid, sp["role"], out, lines)
        result = await qc.check(t, sp, ctx["idea"], ctx["product"], base, out)
        t.keep(name, "picture", prompt, config.CALL_PRICES["image"] if config.live_media() else 0.0, sp["role"])
        sc.update(file=name, final_prompt=prompt, refs=[r.name for r in refs], attempts=attempt + 1)
        if not result["retry"]:
            break
    sc.update(badges=result["badges"], approved=False,
              flag=result["reason"] + " Tried 3 times; check it yourself." if result["retry"] else "")


def init_scenes(ctx: dict) -> None:
    ctx.setdefault("scenes", {})
    for sid in order():
        sc = ctx["scenes"].setdefault(sid, {})
        sc["source"] = cold_source(ctx, sid)
        sc.setdefault("zoom", scene_of(ctx, sid).get("zoom") or STYLE.scene(sid).get("zoom", "in"))


async def images(ctx, t):
    ctx["idea"] = approved_idea(ctx)
    init_scenes(ctx)
    todo = [sid for sid in order() if not ctx["scenes"][sid]["source"] and not ctx["scenes"][sid].get("file")]
    guard(t, ctx, "the scene pictures", len(todo) * (config.CALL_PRICES["image"] + 2 * config.CALL_PRICES["vision"]))
    for sid in todo:
        await make_image(ctx, t, sid)
    flagged = [f"{sid}: {ctx['scenes'][sid]['flag']}" for sid in order() if ctx["scenes"][sid].get("flag")]
    return {"Result": f"{len(todo)} pictures made and checked", "Flagged": flagged}


def badge_list(sc: dict) -> list:
    return [*sc.get("badges", []), *([["bad", sc["flag"]]] if sc.get("flag") else [])]


async def ok_images(ctx, t):
    board = []
    for sid in order():
        sc, sp = ctx["scenes"][sid], STYLE.scene(sid)
        if sc["source"]:
            board.append({"id": sid, "role": sp["role"], "kind": "picture", "file": ctx["scenes"][sc["source"]].get("file"),
                          "note": f"Cold open: shows the {sc['source']} reaction.", "approved": True, "actions": []})
            continue
        board.append({"id": sid, "role": sp["role"], "kind": "picture", "file": sc.get("file"), "approved": sc.get("approved", False),
                      "prompt": sc.get("prompt") or scene_of(ctx, sid)["image_prompt"], "badges": badge_list(sc),
                      "attempts": sc.get("attempts", 0), "problem": ctx.get("problems", {}).get(sid),
                      "actions": ["approve", "regenerate"]})
    return {"context": f"Approve every picture, or change its prompt and make it again (about {money(config.CALL_PRICES['image'])} "
                       "each). The checks are hints: look at the strap, the hands and the engraving yourself.",
            "board": board, "fields": [], "warnings": []}


def check_images(ctx, values) -> list[str]:
    missing = [sid for sid in order() if not ctx["scenes"][sid]["source"] and not ctx["scenes"][sid].get("approved")]
    return [f"Approve every picture first ({', '.join(missing)})."] if missing else []


# ---- 5 voice ----
def allowed_seconds(sid: str) -> float:
    return STYLE.scene(sid)["max"] - spec()["voice"]["pad_seconds"]


async def shorten(ctx: dict, t, sid: str, seconds: float) -> str | None:
    """Ask the idea model for a shorter version of one line. None if it could not."""
    if not config.text_model():
        return None
    chars = int(allowed_seconds(sid) * spec()["voice"]["chars_per_second"])
    line = scene_of(ctx, sid)["vo"]
    t.can_spend(config.CALL_PRICES["idea"])
    answer = await t.ai_json(
        "You shorten one line of a German TikTok voiceover. Keep the meaning, the warm spoken tone and the story flow. "
        f"At most {chars} characters, at most 12 words, no exclamation marks, no prices. Key: \"vo\".",
        _outside(json.dumps({"story": [s["vo"] for s in ctx["idea"]["scenes"]], "scene": sid, "line": line,
                             "spoken_seconds": round(seconds, 1), "allowed_seconds": allowed_seconds(sid)}, ensure_ascii=False), "line"),
        kind="idea", scene=sid)
    new = (answer or {}).get("vo", "").strip() if isinstance(answer, dict) else ""
    return new if new and "!" not in new and len(compliance.words(new)) <= 12 and len(new) < len(line) else None


async def make_voice(ctx: dict, t, sid: str, reshorten: bool = True) -> None:
    sc, voice = ctx["scenes"][sid], spec()["voice"]
    text = scene_of(ctx, sid)["vo"]
    name, out = t.new_file("wav")
    if config.live_media():
        t.can_spend(config.CALL_PRICES["tts"])
    cost = await tts.speak(text, out, voice["style"], voice["chars_per_second"])
    if cost:
        t.spent(config.TTS_MODEL, cost, "tts", sid)
    seconds, allowed, note = tts.seconds(out), allowed_seconds(sid), ""
    if seconds > allowed and reshorten and (shorter := await shorten(ctx, t, sid, seconds)):
        scene_of(ctx, sid)["vo"] = shorter
        return await make_voice(ctx, t, sid, reshorten=False)
    if allowed < seconds <= allowed * voice["max_speedup"]:
        faster, path = t.new_file("wav")
        await asyncio.to_thread(editor._run, ["-i", str(out), "-filter:a", f"atempo={seconds / allowed:.4f}", str(path)])
        note = f"Spoken {seconds / allowed:.0%} speed to fit."
        name, seconds = faster, tts.seconds(path)
    elif seconds > allowed:
        note = f"Takes {seconds:.1f} s; the scene allows {allowed:.1f} s, so it runs longer. Shorten the line."
    sc.update(audio=name, vo_seconds=round(seconds, 2), vo_text=scene_of(ctx, sid)["vo"], vo_note=note)


def timeline(ctx: dict) -> list[dict]:
    """Seconds per scene: voice + pad, within the scene's min and max (longer only if the line cannot be shorter).
    If the whole video would be shorter than the minimum, the still scenes grow up to their max."""
    pad, rows = spec()["voice"]["pad_seconds"], []
    for sid in order():
        sp, sc = STYLE.scene(sid), ctx["scenes"][sid]
        want = sc.get("vo_seconds", 0) + pad
        rows.append({"id": sid, "seconds": max(sp["min"], min(want, sp["max"])) if want <= sp["max"] else want,
                     "max": sp["max"], "clip": is_clip(ctx, sid)})
    card = spec()["end_card"]
    low = spec()["total_seconds"][0] - card["seconds"] + card["dissolve_frames"] / editor.FPS
    for _ in range(20):
        short = low - sum(r["seconds"] for r in rows)
        grow = [r for r in rows if not r["clip"] and r["seconds"] < r["max"]]
        if short <= 0.01 or not grow:
            break
        for r in grow:
            r["seconds"] = min(r["max"], r["seconds"] + short / len(grow))
    return [{"id": r["id"], "seconds": round(r["seconds"], 2)} for r in rows]


def is_clip(ctx: dict, sid: str) -> bool:
    src = ctx["scenes"][sid].get("source") or sid
    return scene_type(src, ctx["cost_mode"]) == "clip"


def segments(ctx: dict, t, final: bool) -> tuple[list, list]:
    segs, voices, start = [], [], 0.0
    for row in timeline(ctx):
        sid = row["id"]
        sc, sp = ctx["scenes"][sid], STYLE.scene(sid)
        src = ctx["scenes"][sc["source"]] if sc.get("source") else sc
        if final and is_clip(ctx, sid) and src.get("clip"):
            clip_in = sc.get("clip_in", spec()["cold_open"]["clip_in"] if sc.get("source") else spec()["clip"]["default_in"])
            segs.append(editor.Segment("clip", t.file(src["clip"]), row["seconds"], clip_in=clip_in, mute=True))
        else:
            segs.append(editor.Segment("still", t.file(src["file"]), row["seconds"], zoom=sc.get("zoom", "in"), slow=bool(sp.get("slow"))))
        if sc.get("audio"):
            voices.append(editor.Voice(start + 0.15, t.file(sc["audio"]), sc.get("vo_text", ""), sp.get("caption_y")))
        start += editor.frames(row["seconds"]) / editor.FPS
    return segs, voices


def card() -> dict:
    return {**spec()["end_card"], "small": END_LINE}


def captions() -> dict:
    return {**spec()["captions"], "label": LABEL}


def ambience(ctx: dict, t) -> Path | None:
    """The room sound for this video: one of your files in sfx/ambience, a different one from video to video. None if there is none."""
    folder = t.data_dir("sfx/ambience")
    if ctx.get("ambience") and (folder / ctx["ambience"]).is_file():
        return folder / ctx["ambience"]
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac"))
    if not files:
        return None
    ctx["ambience"] = files[t.run_id % len(files)].name
    return folder / ctx["ambience"]


def track(ctx: dict, t) -> dict | None:
    """The background music: a kept track of the script's mood from your library. The preview and the final video use the same one."""
    files, mood, live = t.data_dir("music").parent, normalize(ctx["idea"], ctx)["music_mood"], config.live_media()
    chosen = next((x for x in music.tracks(files) if x["id"] == ctx.get("music") and x["kept"] and x["mood"] == mood
                   and not (live and x["provider"] == music.DRY)), None) or music.pick(files, mood, live)
    ctx["music"] = chosen["id"] if chosen else ""
    return chosen


def music_note(ctx: dict) -> list[str]:
    return [] if ctx.get("music") else [f"No music: the library has no kept track with the mood {normalize(ctx['idea'], ctx)['music_mood']}. "
                                        "Add one on the Music page before the next step, or go on without."]


async def render(ctx: dict, t, final: bool) -> str:
    segs, voices = segments(ctx, t, final)
    song = track(ctx, t)
    name, out = t.new_file("mp4")
    info = await asyncio.to_thread(editor.build, segs, voices, out, hook=ctx["idea"]["hook_text"], captions=captions(),
                                   card=card(), audio=spec()["audio"], preview=not final, ambience=ambience(ctx, t),
                                   music=song)
    ctx["length" if final else "preview_length"] = info["seconds"]
    if final:
        version = t.save_timeline(info["timeline"], name)
        if song:  # always also without music, for TikTok's own music library. The Videos page and the outbox offer this file.
            quiet = out.parent / "videos" / str(t.run_id) / f"v{version:04d}-nomusic.mp4"
            await asyncio.to_thread(music.without, info["timeline"], out.parent, out, quiet)
    return name


async def voice(ctx, t):
    guard(t, ctx, "the voiceover", 7 * config.CALL_PRICES["tts"] + 2 * config.CALL_PRICES["idea"])
    for sid in order():
        if not ctx["scenes"][sid].get("audio"):
            await make_voice(ctx, t, sid)
    ctx["preview"] = await render(ctx, t, final=False)
    return {"Result": "Voice made for every scene", "Length": f"{ctx['preview_length']:.1f} s", "file": ctx["preview"]}


async def ok_voice(ctx, t):
    rows = {r["id"]: r["seconds"] for r in timeline(ctx)}
    board = []
    for sid in order():
        sc = ctx["scenes"][sid]
        src = ctx["scenes"][sc["source"]] if sc.get("source") else sc
        board.append({"id": sid, "role": STYLE.scene(sid)["role"], "kind": "voice", "file": src.get("file"), "audio": sc.get("audio"),
                      "text": sc.get("vo_text", ""), "seconds": rows[sid], "vo_seconds": sc.get("vo_seconds"),
                      "badges": [["warn", sc["vo_note"]]] if sc.get("vo_note") else [], "problem": ctx.get("problems", {}).get(sid),
                      "actions": ["line"]})
    low, high = spec()["total_seconds"]
    warn = [] if low <= ctx.get("preview_length", 0) <= high + 0.5 else [
        f"The video is {ctx.get('preview_length', 0):.1f} s long; it should be {low}-{high} s."]
    warn += music_note(ctx)
    clips, nxt = clip_scenes(ctx), "Next: the final edit (free)."
    for row in board:
        if row["id"] in clips:
            row.update(model_menu(ctx, t, row["id"]), actions=["line", "model"])
    if clips:
        try:
            cost, spent = clips_cost(ctx, t, clips), t.run_cost()
            nxt = (f"Next: {len(clips)} AI clip(s), about {money(cost)}. This video so far: {money(spent)}, in total about {money(spent + cost)}. "
                   f"Choose the video model on the clip's card.")
        except ValueError as err:
            warn.append(str(err))
            nxt = "Next: the AI clips. Choose a video model on the clip's card first."
    return {"context": "Play the slideshow with the voice. Change a line and only that line is spoken again. " + nxt,
            "file": ctx["preview"], "board": board, "fields": [], "warnings": warn}


# ---- 6 clips ----
def motion(ctx: dict, t, sid: str) -> str:
    sc, scene = ctx["scenes"][sid], scene_of(ctx, sid)
    return realism.motion_prompt({**scene, "motion": sc.get("motion") or scene.get("motion", "")},
                                 t.lessons(role=STYLE.scene(sid)["role"]).get("video", []))


async def make_clip(ctx: dict, t, sid: str) -> None:
    sc, choice, prompt = ctx["scenes"][sid], offer(ctx, t, sid), motion(ctx, t, sid)
    name, out = t.new_file("mp4")
    made = await t.video(t.file(sc["file"]), prompt, choice, out, scene=sid, free=not config.live_media())
    t.keep(name, "clip", prompt, made["cost"], STYLE.scene(sid)["role"])
    sc.update(clip=name, clip_prompt=prompt, clip_ok=False, clip_seconds=choice["seconds"],
              clip_info={"model": choice["name"], "seconds": choice["seconds"], "resolution": choice["resolution"], **made})
    sc["clip_in"] = min(sc.get("clip_in", spec()["clip"]["default_in"]), clip_latest(ctx, sid))


def clip_latest(ctx: dict, sid: str) -> float:
    """The latest start at which the clip still fills its scene."""
    src = ctx["scenes"][ctx["scenes"][sid].get("source") or sid]
    length = next(r["seconds"] for r in timeline(ctx) if r["id"] == sid)
    return round(max(src.get("clip_seconds", 8) - length, 0.0), 2)  # clips from before this was stored are 8 s long


async def clips(ctx, t):
    todo = [sid for sid in clip_scenes(ctx) if not ctx["scenes"][sid].get("clip")]
    needed = [sid for sid in order() if is_clip(ctx, sid)]
    if not needed:
        ctx.setdefault("skip", []).append("ok_clips")
        return {"Result": "No AI clip in this cost mode. The pictures move slowly instead."}
    guard(t, ctx, f"{len(todo)} AI clip(s)", clips_cost(ctx, t, todo))
    for sid in todo:
        await make_clip(ctx, t, sid)
    return {"Result": f"{len(todo)} clip(s) made", "Scenes": ", ".join(needed)}


async def ok_clips(ctx, t):
    board = []
    for sid in order():
        if not is_clip(ctx, sid):
            continue
        sc = ctx["scenes"][sid]
        src = ctx["scenes"][sc["source"]] if sc.get("source") else sc
        default_in = spec()["cold_open"]["clip_in"] if sc.get("source") else spec()["clip"]["default_in"]
        board.append({"id": sid, "role": STYLE.scene(sid)["role"], "kind": "clip", "file": src.get("clip"),
                      "clip_in": sc.get("clip_in", default_in), "clip_max": clip_latest(ctx, sid),
                      "approved": sc.get("clip_ok", False) if not sc.get("source") else src.get("clip_ok", False),
                      "note": f"Uses the {sc['source']} clip." if sc.get("source") else "", "made": None if sc.get("source") else sc.get("clip_info"),
                      "motion": sc.get("motion") or scene_of(ctx, sid).get("motion", ""), "problem": ctx.get("problems", {}).get(sid),
                      **({} if sc.get("source") else model_menu(ctx, t, sid)),
                      "actions": ["clip_set"] if sc.get("source") else ["approve", "regenerate", "clip_set"]})
    return {"context": "Approve each clip and set where it starts (the first frames often look stiff). Not good? Make it again, also with "
                       f"another model; the price is next to each model. This video has cost {money(t.run_cost())} so far.",
            "board": board, "fields": [], "warnings": []}


def check_clips(ctx, values) -> list[str]:
    missing = [sid for sid in order() if is_clip(ctx, sid) and not ctx["scenes"][sid].get("source")
               and not ctx["scenes"][sid].get("clip_ok")]
    return [f"Approve every clip first ({', '.join(missing)})."] if missing else []


# ---- 7 edit, approve, outbox ----
async def assemble(ctx, t):
    ctx["video"] = await render(ctx, t, final=True)
    script = "\n".join(f"{s['id']} {s['role']}: {s['vo']}" for s in ctx["idea"]["scenes"])
    t.keep(ctx["video"], "video", f"Engraving: {compliance.engraving_text(ctx['idea'])}\nHook: {ctx['idea']['hook_text']}\n{script}")
    return {"Result": "Video edited", "Length": f"{ctx['length']:.1f} s", "file": ctx["video"]}


async def ok_video(ctx, t):
    low, high = spec()["total_seconds"]
    warn = [] if low <= ctx["length"] <= high + 0.5 else [f"The video is {ctx['length']:.1f} s long; it should be {low}-{high} s."]
    if not ctx.get("music"):
        warn.append("This video has no music, because the library has no kept track of its mood.")
    caption = ctx.get("edits", {}).get("caption") or ctx["idea"]["caption"]
    return {"context": f"Watch it once with sound. This run cost {money(t.run_cost())} so far.", "file": ctx["video"],
            "warnings": warn, "fields": [dict(key="caption", label="TikTok caption", value=caption, long=True)]}


def check_video(ctx, values) -> list[str]:
    errs = []
    for check in (compliance.PRICE, compliance.CLAIMS):
        if check.search(values.get("caption", "")):
            errs.append("The caption may not contain prices, delivery promises, customers or ratings.")
    return errs


async def ready(ctx, t):
    t.outbox("TikTok video", ctx["idea"]["title"], ctx["edits"]["caption"], ctx["video"])
    how = "Add music in TikTok. "
    if ctx.get("music"):
        how = "To use music from TikTok's library instead, download the version without music. "
        try:
            music.used(t.data_dir("music").parent, ctx["music"])
        except LookupError:  # the track was deleted after the video was made
            pass
    return {"Result": "In the outbox", "Remember": "Switch on the AI label in TikTok when you post. " + how +
                                                   "Then enter the numbers on the Experiments page.", "file": ctx["video"]}


# ---- board actions ----
async def act_approve(ctx, t, sid, payload):
    sc = ctx["scenes"][sid]
    key = "clip_ok" if payload.get("what") == "clip" else "approved"
    sc[key] = bool(payload.get("approved", True))


async def act_regenerate(ctx, t, sid, payload):
    sc = ctx["scenes"][sid]
    if payload.get("what") == "clip":
        if payload.get("motion", "").strip():
            sc["motion"] = payload["motion"].strip()[:400]
        if payload.get("model"):
            await act_model(ctx, t, sid, payload)
        guard(t, ctx, "a new clip", clips_cost(ctx, t, [sid]))
        await make_clip(ctx, t, sid)
        return
    prompt = str(payload.get("prompt", "")).strip()[:900]
    if prompt:
        if sid != "S5" and compliance.QUOTED.search(prompt):
            raise ValueError("Only the engraving scene may contain quoted text.")
        sc["prompt"] = prompt
    guard(t, ctx, "a new picture", config.CALL_PRICES["image"] + 2 * config.CALL_PRICES["vision"])
    await make_image(ctx, t, sid)


async def act_line(ctx, t, sid, payload):
    text = " ".join(str(payload.get("text", "")).split())
    problems_ = []
    if not text:
        problems_.append("The line is empty.")
    if "!" in text:
        problems_.append("No exclamation marks.")
    if len(compliance.words(text)) > spec()["voice"]["words_per_scene"]:
        problems_.append("At most 12 words.")
    if compliance.PRICE.search(text) or compliance.CLAIMS.search(text) or compliance.SUPERLATIVE.search(text):
        problems_.append("No prices, promises, customer claims or superlatives.")
    if problems_:
        raise ValueError(" ".join(problems_))
    scene_of(ctx, sid)["vo"] = text
    await make_voice(ctx, t, sid, reshorten=False)
    ctx["preview"] = await render(ctx, t, final=False)


async def act_model(ctx, t, sid, payload):
    """Another video model for this clip only."""
    ctx["scenes"][sid]["model"] = prices.model(str(payload.get("model", "")))["id"]


async def act_clip_set(ctx, t, sid, payload):
    sc = ctx["scenes"][sid]
    if "clip_in" in payload:
        sc["clip_in"] = round(min(max(float(payload["clip_in"]), 0.0), clip_latest(ctx, sid)), 2)


# ---- how a run starts ----
def from_text(wish, t):
    mode = t.video_settings().get("cost_mode") or spec()["default_cost_mode"]
    return {"cost_mode": mode, "wish": wish}


def make_bot(style) -> dict:
    global STYLE
    STYLE = style
    b = style.spec["bot"]
    modes = list(style.spec["cost_modes"])
    nodes = [node("brief", "Catalog and cast", "data", 0, 0, "Checks that there is a product and an approved cast."),
             node("pick", "Next experiment", "rule", 1, 0, "Picks angle, hook, tone, occasion, cast and product (70% best, 30% least used)."),
             node("ok_variant", "Experiment OK?", "human", 2, 0, "You can change every choice. Nothing is paid yet."),
             node("idea", "Script", "ai", 3, 0, "Writes the 7 scenes, voiceover and engraving, checked against the schema and rules."),
             node("ok_idea", "Is the script good?", "human", 4, 0, "You edit any field or ask for a new version."),
             node("images", "Scene pictures", "ai", 5, 0, "7 pictures with your cast and strap, each checked automatically."),
             node("ok_images", "Pictures OK?", "human", 6, 0, "You approve or remake each picture."),
             node("voice", "Voiceover", "ai", 7, 0, "German voice per line, then a slideshow preview."),
             node("ok_voice", "Voice OK?", "human", 8, 0, "You listen and change single lines."),
             node("clips", "AI clips", "ai", 9, 0, "Only now: 0-2 clips, depending on the cost mode."),
             node("ok_clips", "Clips OK?", "human", 10, 0, "You approve each clip and set where it starts."),
             node("assemble", "Edit", "rule", 11, 0, "1080x1920, captions, hook text, label, end card, sound to -14 LUFS. Free."),
             node("ok_video", "Final video OK?", "human", 12, 0, "You watch it and edit the caption."),
             node("ready", "Ready to post", "out", 13, 0, "Video and caption in the outbox.")]
    return dict(
        id=b["id"], name=b["name"], job=b["job"], words=b.get("words", ""),
        allow=["ai", "media", "profile", "products", "outbox"], defaults={"budget": 50.0, "every_days": 6}, can_repeat=True,
        inputs=[dict(key="cost_mode", label="Cost mode", type="select", options=modes),
                dict(key="wish", label="Special wish (optional)", type="line", optional=True)],
        title=lambda i, store: f"Gift story ({i.get('cost_mode', '')})", from_text=from_text,
        nodes=nodes, edges=[f"{a['id']}>{z['id']}" for a, z in zip(nodes, nodes[1:])],
        steps=dict(brief=brief, pick=pick, ok_variant=ok_variant, idea=idea, ok_idea=ok_idea, images=images, ok_images=ok_images,
                   voice=voice, ok_voice=ok_voice, clips=clips, ok_clips=ok_clips, assemble=assemble, ok_video=ok_video, ready=ready),
        validate=dict(ok_variant=check_variant, ok_idea=check_idea, ok_images=check_images, ok_clips=check_clips,
                      ok_video=check_video),
        actions=dict(approve=act_approve, regenerate=act_regenerate, line=act_line, clip_set=act_clip_set, model=act_model),
        estimate=estimate, model_slots=[m for m in modes if any(scene_type(s["id"], m) == "clip" for s in style.spec["scenes"])],
        retry_settable={"cost_mode": modes})
