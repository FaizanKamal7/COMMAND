"""The hard rules for a ugc_story plan, checked in code: template, cast and looks, locations, prop states, sources, clip
actions, readable text, lengths, and what viewers see and hear. errors stop approval; warnings are shown to the owner."""
import copy
import re

from app import editor, music
from workspaces.engraving import catalog, compliance, critic

VARIANT = ("template", "angle", "hook_type", "engraving_tone", "occasion", "cast_id", "product_id")
REAL = ("real_photo", "real_clip")
ZOOMS = ("in", "out", "pan_left", "pan_right")
OWN_TEXT = re.compile(r"\b(dein\w*|euer\w*|eure\w*|ihr\w*)\s+(\w+\s+)?(text|spruch|name\w*|gravur|wunschtext)\b", re.I)
SWITCHED_OFF = re.compile(r"\b(schick\w*\s+(uns|ihn|sie|es)|einschicken|einsenden|für\s+firmen|firmenkunden|firmenlogo|mitarbeitergeschenk\w*)\b", re.I)


def beat_spec(spec: dict, template: str, role: str) -> dict | None:
    return next((b for b in spec["templates"][template]["beats"] if b["role"] == role), None)


def every_shot(spec: dict, mode: str) -> bool:
    """Whether this cost mode turns every picture into a video clip."""
    return bool(spec["cost_modes"].get(mode, {}).get("every_shot"))


def speaks(beat: dict, shot: dict) -> bool:
    """Whether the person in this shot says the whole line of the beat."""
    return bool(shot.get("talking")) and shot["source"] == "ai_clip" and len(beat["shots"]) == 1


def shots(plan: dict) -> list[tuple[dict, dict]]:
    """(beat, shot) in the order of the video."""
    return [(b, s) for b in plan["beats"] for s in b["shots"]]


def hook_text(plan: dict) -> str:
    return " ".join(w.get("text", "") for w in plan.get("hook_words", []))


# ---- code wins over the model for what is not creative ----
def normalize(made: dict, spec: dict, variant: dict, mode: str) -> dict:
    """Fill in the chosen variant, caption modes and movements, allow only the clips the cost mode pays for, and list every
    real shot without a file under missing_footage. Expects an answer that fits the schema, or leaves it as it is."""
    made = copy.deepcopy(made)
    made.update({k: variant[k] for k in VARIANT})
    if isinstance(made.get("engraving"), dict):
        made["engraving"].setdefault("line2", "")
    if str(made.get("music_mood")) not in music.MOODS:
        made["music_mood"] = {"funny": "funny", "cheeky_mild": "funny", "romantic": "romantic"}.get(variant["engraving_tone"], "warm")
    beats, missing = made.get("beats"), made.get("missing_footage")
    if not isinstance(beats, list) or not all(isinstance(b, dict) and isinstance(b.get("shots"), list)
                                              and all(isinstance(s, dict) for s in b["shots"]) for b in beats):
        return made
    open_shots, count, all_clips = {}, 0, every_shot(spec, mode)
    for b in beats:
        sp, clips = beat_spec(spec, variant["template"], b.get("role")) or {}, 0
        b["caption_mode"] = sp.get("caption_mode", "single_word")
        hero = b["caption_mode"] != "kinetic_hook" and any(s.get("product_visible") == "hero" for s in b["shots"])
        b["caption_y"] = sp.get("caption_y", 0.68 if hero else 0.52)  # words do not lie on a product in the middle
        if all_clips:
            _one_clip(b, sp)
        for s in b["shots"]:
            if s.get("source") == "ai_clip" and not all_clips:
                clips += 1
                if clips > 1 or mode not in sp.get("clip", []):
                    s["source"], s["talking"] = "ai_still", False
            if s.get("source") != "ai_clip" and s.get("zoom") not in ZOOMS:
                s["zoom"] = ("in", "pan_right", "out", "pan_left")[count % 4]
            if s.get("source") in REAL and not s.get("footage_id"):
                open_shots[s.get("id")] = s
            count += 1
    if isinstance(made.get("end_card"), dict):
        made["end_card"]["snow"] = made["end_card"].get("snow") is True and variant["occasion"] == "weihnachten"
    listed = {m["for_shot"]: m for m in missing if isinstance(m, dict) and "for_shot" in m} if isinstance(missing, list) else {}
    made["missing_footage"] = [listed.get(sid) or {"what": s.get("image_prompt", "")[:300], "seconds": 4 if s["source"] == "real_clip" else 1,
                                                   "for_shot": sid} for sid, s in open_shots.items()]
    return made


CALM_PERSON = "Small natural movement: breathing, a blink, a slight turn of the head and a small smile. Gentle handheld sway."
CALM_THING = "Nothing in the picture moves. Only the camera moves: a slow, steady push-in."


def _one_clip(b: dict, sp: dict) -> None:
    """For a video in which every shot is a clip: one longer shot per beat, and the person in a talk beat speaks. Your own clips stay."""
    if not b["shots"]:
        return
    if not any(s.get("source") == "real_clip" for s in b["shots"]):
        b["shots"] = [next((s for s in b["shots"] if s.get("product_visible") == "hero"), b["shots"][0])]
    for s in b["shots"]:
        text = bool(sp.get("engraving")) and s.get("product_visible") == "hero"
        if s.get("source") == "ai_still" and not text:
            s["source"] = "ai_clip"
        elif s.get("source") == "ai_clip" and text:  # the picture shows the exact text; the app adds the camera movement
            s["source"] = "ai_still"
        if s["source"] == "ai_clip":
            s["motion"] = str(s.get("motion") or "").strip() or (CALM_PERSON if s.get("people") else CALM_THING)
        s["talking"] = bool(sp.get("talk")) and s["source"] == "ai_clip" and isinstance(s.get("people"), list) and len(s["people"]) == 1


# ---- how long everything is ----
def lengths(plan: dict, spec: dict, spoken: dict[str, float] | None = None) -> list[dict]:
    """Seconds of every beat and shot. spoken: the real length of each beat's line; without it, it is estimated.
    A video that would be too short gets longer beats, up to each beat's max."""
    voice, rows = spec["voice"], []
    for b in plan["beats"]:
        sp = beat_spec(spec, plan["template"], b["role"])
        want = (spoken or {}).get(b["id"], compliance.estimate_seconds(b["vo"], voice["chars_per_second"])) + voice["pad_seconds"]
        fixed = any(speaks(b, s) for s in b["shots"])  # a clip that speaks is as long as its line
        rows.append({"id": b["id"], "seconds": max(sp["min"], want), "max": 0 if fixed else sp["max"], "shots": b["shots"]})
    card = spec["end_card"]
    low = spec["total_seconds"][0] - card["seconds"] + card["dissolve_frames"] / editor.FPS
    for _ in range(20):
        short, grow = low - sum(r["seconds"] for r in rows), [r for r in rows if r["seconds"] < r["max"]]
        if short <= 0.01 or not grow:
            break
        for r in grow:
            r["seconds"] = min(r["max"], r["seconds"] + short / len(grow))
    return [{"id": r["id"], "seconds": round(r["seconds"], 2), "shots": split(r["shots"], r["seconds"], voice["min_shot"])} for r in rows]


def split(beat_shots: list[dict], seconds: float, least: float) -> list[dict]:
    """Share a beat's time between its shots by weight, each at least `least` seconds."""
    free, total = max(seconds - least * len(beat_shots), 0), sum(s["weight"] for s in beat_shots)
    base = min(least, seconds / len(beat_shots))
    return [{"id": s["id"], "seconds": base + free * s["weight"] / total} for s in beat_shots]


def total_seconds(rows: list[dict], spec: dict) -> float:
    return sum(r["seconds"] for r in rows) + spec["end_card"]["seconds"] - spec["end_card"]["dissolve_frames"] / editor.FPS


# ---- the checks ----
def check(plan: dict, spec: dict, product: dict, variant: dict, recent: list[dict], real: list[dict],
          written_for: str = "") -> tuple[list[str], list[str]]:
    """For a plan that fits the schema. real: the footage list the plan could choose from. written_for: the category a dry run's
    example plan is about; its texts may then name that product and be longer than yours allows."""
    template = spec["templates"][variant["template"]]
    if not template["enabled"]:
        return [f"The template {variant['template']} is switched off."], []
    errors = [f'{k} must be "{variant[k]}" (the chosen experiment), not "{plan[k]}".' for k in VARIANT if plan[k] != variant[k]]
    warnings: list[str] = []
    if errors:
        return errors, warnings
    errors += _beats(plan, template)
    if errors:  # without the right beats the other checks would only repeat the same mistake
        return errors, warnings
    _bible(plan, spec, errors)
    _sources(plan, spec, real, errors, warnings)
    _footage(plan, spec, real, errors, warnings, written_for)
    _words(plan, spec, template, product, recent, errors, warnings, written_for)
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings))


def _beats(plan: dict, template: dict) -> list[str]:
    roles, left = [b["role"] for b in plan["beats"]], list(template["beats"])
    for role in roles:
        while left and left[0]["role"] != role and left[0].get("optional"):
            left.pop(0)
        if not left or left[0]["role"] != role:
            break
        left.pop(0)
    else:
        left = [b for b in left if not b.get("optional")]
        if not left:
            ids = [s["id"] for _, s in shots(plan)]
            wrong = [s["id"] for b, s in shots(plan) if s["id"][:-1] != b["id"]]
            if len(set(ids)) != len(ids) or len({b["id"] for b in plan["beats"]}) != len(roles) or wrong:
                return ["Every beat needs its own id (B1, B2, ...), and its shots are called B1a, B1b, ..."]
            return []
    need = ", ".join(b["role"] + (" (optional)" if b.get("optional") else "") for b in template["beats"])
    return [f"The beats must be, in this order: {need}. The plan has: {', '.join(roles)}."]


def _bible(plan: dict, spec: dict, errors: list[str]) -> None:
    """People, looks, locations and props: only what the bible defines, and nothing that changes without a reason."""
    bible = plan["bible"]
    looks = {c["role"]: c["looks"] for c in bible["cast"]}
    states = {p["id"]: p["states"] for p in bible["props"]}
    for name, ids in (("location", [x["id"] for x in bible["locations"]]), ("prop", [x["id"] for x in bible["props"]]),
                      ("cast role", [x["role"] for x in bible["cast"]])):
        if len(set(ids)) != len(ids):
            errors.append(f"The bible defines a {name} twice.")
    places = {x["id"] for x in bible["locations"]}
    worn: dict[tuple[str, str], tuple[str, str]] = {}   # (who, where) -> (look, first shot)
    now: dict[str, tuple[int, str, str]] = {}           # prop -> (state number, shot, beat)
    for beat, s in shots(plan):
        sid, sp = s["id"], beat_spec(spec, plan["template"], beat["role"])
        if s["location"] not in places:
            errors.append(f'{sid}: the location "{s["location"]}" is not in the bible.')
        roles = [p["role"] for p in s["people"]]
        if len(roles) > 2:
            errors.append(f"{sid}: at most 2 people in one picture.")
        if len(set(roles)) != len(roles):
            errors.append(f"{sid}: the same person appears twice.")
        for p in s["people"]:
            who, look = p["role"], p["look"]
            if who not in looks:
                errors.append(f'{sid}: the person "{who}" is not in the bible.')
                continue
            if who not in sp["people"]:
                errors.append(f"{sid}: the {who} does not belong in the beat {beat['role']}.")
            if look not in looks[who]:
                errors.append(f'{sid}: the look "{look}" of the {who} is not in the bible.')
                continue
            before = worn.setdefault((who, s["location"]), (look, sid))
            if before[0] != look:
                errors.append(f"{sid}: the {who} wears another look than in {before[1]}, but both are in {s['location']}. "
                              "Clothes may only change with the location.")
        seen = [p["id"] for p in s["props"]]
        if len(set(seen)) != len(seen):
            errors.append(f"{sid}: a prop is listed twice.")
        for p in s["props"]:
            if p["id"] not in states:
                errors.append(f'{sid}: the prop "{p["id"]}" is not in the bible.')
                continue
            if p["state"] not in states[p["id"]]:
                errors.append(f'{sid}: the prop {p["id"]} has no state "{p["state"]}".')
                continue
            n = states[p["id"]].index(p["state"])
            if p["id"] in now:
                was, shot, in_beat = now[p["id"]]
                old = states[p["id"]][was]
                if n < was:
                    errors.append(f"{sid}: {p['id']} goes back from {old} ({shot}) to {p['state']}. States only move forward.")
                elif n > was + 1:
                    errors.append(f"{sid}: {p['id']} jumps from {old} ({shot}) to {p['state']} and skips {states[p['id']][was + 1]}.")
                elif n == was + 1 and in_beat == beat["id"] and p["id"] not in s.get("shows_change", []):
                    errors.append(f"{sid}: {p['id']} changes from {old} to {p['state']} inside one beat. Show the change (shows_change) "
                                  "or move it to the next beat.")
            now[p["id"]] = (n, sid, beat["id"])


def _sources(plan: dict, spec: dict, real: list[dict], errors: list[str], warnings: list[str]) -> None:
    """Real footage where the template asks for it, only simple actions in AI clips, readable text only in the engraving."""
    have = {f["id"]: f for f in real}
    lines = [x.strip() for x in (plan["engraving"]["line1"], plan["engraving"]["line2"]) if x.strip()]
    for beat in plan["beats"]:
        sp = beat_spec(spec, plan["template"], beat["role"])
        low, high = sp["shots"]
        if not low <= len(beat["shots"]) <= high:
            errors.append(f"{beat['id']} {beat['role']} has {len(beat['shots'])} shots; it must have {low} to {high}.")
        if sp.get("engraving") and not any(s["product_visible"] == "hero" for s in beat["shots"]):
            errors.append(f"{beat['id']} {beat['role']} must show the product close up (product_visible: hero).")
        if sp["product"] == "none" and any(s["product_visible"] != "none" for s in beat["shots"]):
            errors.append(f"{beat['id']} {beat['role']}: the product is not shown yet in this beat.")
    for beat, s in shots(plan):
        sid, sp, source = s["id"], beat_spec(spec, plan["template"], beat["role"]), s["source"]
        if source not in sp.get("source", (source,)):
            errors.append(f"{sid}: {beat['role']} needs {' or '.join(sp['source'])}, not {source}.")
        if s.get("footage_id"):
            found = have.get(s["footage_id"])
            if source not in REAL:
                errors.append(f"{sid}: only real_photo and real_clip have a footage_id.")
            elif not found or found["source"] != source:
                errors.append(f'{sid}: there is no {source} "{s["footage_id"]}" in the footage list.')
            elif sp.get("engraving") and not found.get("engraving"):
                warnings.append(f"{sid}: the engraving on this real photo must be exactly: {' / '.join(lines)}. Check it.")
        if s["people"] and s["product_visible"] == "hero":
            errors.append(f"{sid}: people and a product close-up do not go together. Use product_visible: small, or no people.")
        prompt = s["image_prompt"]
        if source in ("ai_still", "ai_clip"):
            if sp.get("engraving") and source == "ai_still" and s["product_visible"] == "hero":
                errors += [f'{sid}: the picture prompt must contain the engraving line in quotes: "{x}".' for x in lines if f'"{x}"' not in prompt]
                if {compliance.norm(q) for q in compliance.QUOTED.findall(prompt)} - {compliance.norm(x) for x in lines}:
                    errors.append(f"{sid}: the picture prompt quotes other text than the engraving.")
            elif compliance.QUOTED.search(prompt):
                errors.append(f"{sid}: the picture prompt contains quoted text. Only the engraving may be readable.")
            errors += [f"{sid}: the picture prompt names a brand ({b})." for b in [*compliance.BRANDS, "apple"]
                       if re.search(rf"\b{re.escape(b)}\b", prompt.lower())]
        if source == "ai_clip":
            if not s.get("motion", "").strip():
                errors.append(f"{sid} is an AI clip and needs a motion text.")
            errors += [f'{sid}: an AI clip cannot show {what} ("{word}"). Let it happen in the cut between two shots.'
                       for what, word in critic.forbidden(s.get("motion", ""))]
        elif s.get("talking"):
            errors.append(f"{sid}: only an AI clip can show a talking person.")


def _footage(plan: dict, spec: dict, real: list[dict], errors: list[str], warnings: list[str], written_for: str) -> None:
    """Real shots fit what the plan says about them, and a real shot that exists is used."""
    have, wanted = {f["id"]: f for f in real}, compliance.norm(compliance.engraving_text(plan))
    seconds = {s["id"]: s["seconds"] for row in lengths(plan, spec) for s in row["shots"]}
    must = warnings if written_for else errors  # an example plan was not written for your footage
    starts = clip_starts(plan, spec, real)
    for beat, s in shots(plan):
        sid, sp, item = s["id"], beat_spec(spec, plan["template"], beat["role"]), have.get(s.get("footage_id"))
        need = sp.get("footage")  # for example laser: only a clip of that kind belongs here
        if item:
            text = item.get("engraving", "")
            if text and compliance.norm(text) != wanted:
                errors.append(f'{sid}: this real shot shows the engraving "{text}", so the plan must use exactly this text, or another shot.')
            if need and item["kind"] != need:
                errors.append(f"{sid}: {beat['role']} needs a real shot of the kind {need}, not {item['kind']}.")
            if item["source"] == "real_clip" and item["seconds"] - starts[sid] + 0.05 < seconds[sid]:
                warnings.append(f"{sid}: {item['id']} has only {max(item['seconds'] - starts[sid], 0):.1f} s left for a shot of {seconds[sid]:.1f} s. "
                                "Its last picture stands still at the end.")
            if item.get("orientation") == "landscape":
                warnings.append(f"{sid}: {item['id']} was filmed sideways. Only its middle is visible in a 9:16 video.")
        elif need and any(f["kind"] == need and f["source"] == s["source"] for f in real):
            must.append(f"{sid}: use the real shot of the kind {need} from the footage list.")
        elif sp.get("engraving") and s["source"] == "ai_still" and s["product_visible"] == "hero" and (
                found := next((f for f in real if f.get("engraving")), None)):
            must.append(f'{sid}: there is a real shot of a finished engraving ({found["id"]}). Use it, and use its text "{found["engraving"]}" as the engraving.')


def clip_starts(plan: dict, spec: dict, real: list[dict], spoken: dict[str, float] | None = None) -> dict[str, float]:
    """Where each real clip starts. A clip that is used twice goes on where it stopped, so the same moment is not seen twice."""
    have, used, out = {f["id"]: f for f in real}, {}, {}
    seconds = {s["id"]: s["seconds"] for row in lengths(plan, spec, spoken) for s in row["shots"]}
    for _, s in shots(plan):
        if (item := have.get(s.get("footage_id"))) and item["source"] == "real_clip":
            latest = max(item["seconds"] - seconds[s["id"]], 0)
            out[s["id"]] = round(min(used.get(item["id"], 0.0), latest) if latest else 0.0, 2)
            used[item["id"]] = out[s["id"]] + seconds[s["id"]]
    return out


def _words(plan: dict, spec: dict, template: dict, product: dict, recent: list[dict], errors: list[str],
           warnings: list[str], written_for: str) -> None:
    """Lengths, the engraving, and everything viewers see and hear."""
    voice, words = spec["voice"], compliance.words
    if len(words(plan["title"])) > 6:
        errors.append("The title has more than 6 words.")
    if len(hook_text(plan)) > 70:
        errors.append(f"The hook text has {len(hook_text(plan))} characters; at most 70.")
    if not 1 <= sum(w["weight"] == "big" for w in plan["hook_words"]) <= 3:
        errors.append("The hook text needs 1 to 3 big words.")
    count = sum(len(words(b["vo"])) for b in plan["beats"])
    low, high = template["words_total"]
    if not low <= count <= high:
        errors.append(f"The voiceover has {count} words in total; it must have {low} to {high}.")
    for b in plan["beats"]:
        sp, seconds = beat_spec(spec, plan["template"], b["role"]), compliance.estimate_seconds(b["vo"], voice["chars_per_second"])
        allowed = sp["max"] - voice["pad_seconds"]
        text = f"{b['id']} {b['role']}: the voiceover takes about {seconds:.1f} s to say; the beat allows {allowed:.1f} s"
        if seconds > allowed * voice["max_speedup"]:
            errors.append(f"{text}. Use at most {int(allowed * voice['chars_per_second'])} characters.")
        elif seconds > allowed:
            warnings.append(f"{text}. It is spoken a little faster.")
    total, (short, long) = total_seconds(lengths(plan, spec), spec), spec["total_seconds"]
    if total > long:
        errors.append(f"The video would be {total:.1f} s long; at most {long} s.")
    elif total < short - 0.5:
        warnings.append(f"The video would be only {total:.1f} s long; it should have at least {short} s.")

    e, limit = plan["engraving"], product["engraving_max_chars"]
    room = warnings if written_for else errors  # an example's engraving may be too long for your product; a test video may still be made
    room += [f"Engraving {k} has {len(e[k])} characters; at most {limit}." for k in ("line1", "line2") if len(e[k]) > limit]
    if e["line2"].strip() and product["engraving_lines"] < 2:
        room.append("This product has room for one line of engraving only.")
    said = compliance.norm(" ".join(b["vo"] for b in plan["beats"] if beat_spec(spec, plan["template"], b["role"]).get("engraving")))
    if compliance.norm(compliance.engraving_text(plan)).replace(" ", "") not in said.replace(" ", ""):
        warnings.append("The engraving beat should read the engraving out word for word.")

    texts = {"hook_text": hook_text(plan), "caption": plan["caption"], "slogan": plan["end_card"]["slogan"],
             **{f"{b['id']} voiceover": b["vo"] for b in plan["beats"]}}
    more = compliance.text_problems(texts, product)
    errors += more[0]
    warnings += more[1]
    for where, text in texts.items():
        if not product["custom_allowed"] and OWN_TEXT.search(text):
            errors.append(f"{where}: customers cannot choose their own text for this product.")
        if SWITCHED_OFF.search(text):
            errors.append(f"{where}: sending in your own item and orders for companies are switched off.")
    word = catalog.CATEGORIES[product["category"]]["word"]
    other = {c["word"] for k, c in catalog.CATEGORIES.items() if k != written_for} - {word, ""}
    for where, text in texts.items():
        errors += [f'{where}: this video is about "{product["name"]}", not about a "{x}".' for x in sorted(other)
                   if product["category"] != "other" and re.search(rf"\b{x}\b", text, re.I)]

    real = any(s.get("footage_id") for b, s in shots(plan) if beat_spec(spec, plan["template"], b["role"]).get("engraving"))
    if not real and compliance.norm(compliance.engraving_text(plan)) in {compliance.norm(r.get("engraving", "")) for r in recent}:
        errors.append("This engraving was used in one of the last 30 plans.")
    if compliance.norm(hook_text(plan)) in {compliance.norm(r.get("hook_text", "")) for r in recent}:
        errors.append("This hook was used in one of the last 30 plans.")
    if compliance.norm(plan["title"]) in {compliance.norm(r.get("title", "")) for r in recent}:
        errors.append("This title was used in one of the last 30 plans.")
