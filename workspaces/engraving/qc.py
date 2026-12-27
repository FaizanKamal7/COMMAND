"""Automatic checks on each scene picture before the owner sees it, with a cheap Gemini vision call.

- engraving scene: read the text and compare it with the engraving (case and punctuation ignored); a mismatch makes the
  picture regenerate, at most twice, then it is flagged.
- every scene with the strap: does it match the product photos, and is it attached and shaped naturally? Shown as a
  badge; only an obvious failure (missing buckle, not attached, duplicated buckle) regenerates.
- every other scene: any readable text or logo? Shown as a badge.
Every call is written to the cost ledger. In dry run nothing is called."""
from pathlib import Path

import httpx

from app import config, vision
from app.flows import Blocked

from . import catalog, compliance

ENGRAVING = ('Read the text that is engraved on the leather strap in the first image, exactly as written, line by line. '
             'Answer JSON {"text": "line 1 / line 2", "readable": true or false}.')
STRAP = ("The first image is a generated photo. The other images are reference photos of the real product strap. Compare the "
         "strap in the first image with the references: same color, stitching, buckle and width? Is it attached to the watch at "
         "both lugs (if a watch is shown) and shaped naturally? Is there an obvious failure such as a missing buckle, a strap not "
         "attached to the watch, two buckles or extra straps? Answer JSON {\"match\": bool, \"physics_ok\": bool, "
         "\"obvious_failure\": bool, \"problems\": \"short text\"}.")
TEXT = ('Is there any readable text, letters, numbers, logo or brand mark anywhere in this image? Answer JSON '
        '{"text_or_logo": bool, "what": "short text"}.')


def engraving_matches(read: str, idea: dict) -> bool:
    want = compliance.norm(compliance.engraving_text(idea)).replace(" ", "")
    got = compliance.norm(read).replace(" ", "")
    return bool(want) and want == got


async def _ask(t, sid: str, prompt: str, images: list[Path]) -> dict | None:
    try:
        t.can_spend(config.CALL_PRICES["vision"])
    except Blocked:
        return {"_skipped": "not enough budget left for the check"}
    try:
        answer, cost, tokens_in, tokens_out = await vision.ask(prompt, images)
    except ValueError as err:
        return {"_skipped": str(err)}
    t.spent(config.VISION_MODEL, cost, "vision", sid, tokens_in, tokens_out)
    return answer or {"_skipped": "the check gave no readable answer"}


async def check(t, scene_spec: dict, idea: dict, product: dict | None, catalog_dir: Path, image: Path) -> dict:
    """Returns {"badges": [[level, text]], "retry": bool, "reason": str}. level: ok, warn or bad."""
    sid, out = scene_spec["id"], {"badges": [], "retry": False, "reason": ""}
    if not config.live_media():
        out["badges"].append(["info", "Checks skipped in dry run"])
        return out
    if scene_spec.get("text"):
        a = await _ask(t, sid, ENGRAVING, [image])
        if a.get("_skipped"):
            out["badges"].append(["warn", f"Engraving not checked: {a['_skipped']}"])
        elif engraving_matches(str(a.get("text", "")), idea):
            out["badges"].append(["ok", "Engraving reads correctly"])
        else:
            out["badges"].append(["bad", f'Engraving reads "{a.get("text", "")}"'])
            out["retry"], out["reason"] = True, "The engraving text in the picture is wrong."
    else:
        a = await _ask(t, sid, TEXT, [image])
        if a.get("_skipped"):
            out["badges"].append(["warn", f"Text check skipped: {a['_skipped']}"])
        elif a.get("text_or_logo"):
            out["badges"].append(["warn", f"Readable text or logo: {a.get('what', '')}"[:160]])
        else:
            out["badges"].append(["ok", "No text or logo"])
    if scene_spec.get("product") and product:
        refs = catalog.photo_paths(catalog_dir, product, 3)
        if refs:
            a = await _ask(t, sid, STRAP, [image, *refs])
            if a.get("_skipped"):
                out["badges"].append(["warn", f"Strap not checked: {a['_skipped']}"])
            else:
                if a.get("match") and a.get("physics_ok"):
                    out["badges"].append(["ok", "Strap matches the product"])
                else:
                    what = [x for x, ok in (("does not match the product", a.get("match")), ("looks unnatural", a.get("physics_ok"))) if not ok]
                    out["badges"].append(["warn", f"Strap {' and '.join(what)}: {a.get('problems', '')}"[:200]])
                if a.get("obvious_failure"):
                    out["retry"] = True
                    out["reason"] = out["reason"] or f"Obvious strap failure: {a.get('problems', '')}"[:200]
        else:
            out["badges"].append(["warn", "No product photos, so the strap was not compared"])
    return out


# ---- ugc_story: one question list per picture and per clip ----
QUESTIONS = {  # key: (the question, True = this answer is good, what to say if it is not, does it cost a new try)
    "hands_ok": ("Do all visible hands look natural, with five fingers each and nothing merged? (true if no hand is visible)", "hands or fingers look wrong", True),
    "product_match": ("Is the {thing} in the first image the same product as in the product reference images: colour, material, shape, closure or "
                      "buckle, seams?", "the product does not match your photos", True),
    "size_ok": ("Is the size of the {thing} plausible next to hands and furniture? {size}", "the product has the wrong size", True),
    "contact_ok": ("Does every object rest on something or is it held, with nothing floating or attached in an impossible way?", "something floats or is attached wrongly", True),
    "same_face": ("Is each person in the first image the same person as in the face reference images?", "a face does not match the cast", True),
    "same_scene": ("Compared with the reference image of the shot before, are the clothes and the light the same?", "clothes or light changed since the shot before", False),
    "no_text": ("Is the first image free of readable text, letters, numbers, logos and brand marks?", "there is readable text or a logo", True),
    "empty": ("Is the place empty: no people, no hands, no products?", "the place is not empty", True)}
CLIP = {"product_same": "Does the {thing} keep the same shape, colour and size in all of these frames? (true if it is not visible)",
        "face_same": "Does every face stay the same person with natural features? (true if no face is visible)",
        "hands_ok": "Do hands and fingers stay natural in every frame? (true if none are visible)",
        "nothing_appears": "Is it free of objects that suddenly appear, disappear or change into something else?"}
CLIP_BAD = {"product_same": "the product changes", "face_same": "a face changes", "hands_ok": "hands or fingers warp",
            "nothing_appears": "something appears or disappears"}
READ = ('Read the text that is engraved on the {thing} in the first image, exactly as written, line by line. '
        'Answer JSON {{"text": "line 1 / line 2", "readable": true or false}}.')
BE_STRICT = "Be strict, but answer false only for something a viewer would notice. "


async def _look(t, sid: str, prompt: str, images: list[Path]) -> dict:
    """_ask, but a service that does not answer never throws away a picture that is already paid for."""
    try:
        return await _ask(t, sid, prompt, images)
    except httpx.HTTPError as err:
        return {"_skipped": f"the check did not answer ({type(err).__name__})"}


def _ask_json(intro: str, questions: dict[str, str]) -> str:
    return (intro + BE_STRICT + "Answer JSON with these keys: " + " ".join(f'"{k}" (true or false): {q}' for k, q in questions.items())
            + ' "problems" (short English text): what is wrong and where; empty if nothing is.')


def _verdict(answer: dict, bad: dict[str, str], again: set[str], fine: str) -> dict:
    """Badges and whether to try again. A key the model left out counts as not checked."""
    wrong, open_ = [k for k in bad if answer.get(k) is False], [k for k in bad if not isinstance(answer.get(k), bool)]
    why = " ".join(str(answer.get("problems") or "").split())[:200]
    out = {"badges": [], "retry": any(k in again for k in wrong), "reason": ""}
    if wrong:
        text = ", ".join(bad[k] for k in wrong)
        out["fix"] = f"{text}."  # our own words, so nothing the checker read in the picture gets into the next prompt
        out["reason"] = f"{text[0].upper()}{text[1:]}" + (f": {why}" if why else ".")
        out["badges"].append(["bad" if out["retry"] else "warn", out["reason"]])
    elif not open_:
        out["badges"].append(["ok", fine])
    if open_:
        out["badges"].append(["warn", "Not checked: " + ", ".join(k.replace("_", " ") for k in open_)])
    return out


async def check_story(t, sid: str, image: Path, *, thing: str, size: str = "", refs: list[tuple[str, Path]] = (), product: bool = False,
                      people: bool = False, place: bool = False, engraving: dict | None = None) -> dict:
    """Check one picture of a UGC story. refs: the references it was made with, (what it is, file). engraving: the plan, if
    this picture must show the readable engraving. Same answer as check()."""
    if not config.live_media():
        return {"badges": [["info", "Checks skipped in dry run"]], "retry": False, "reason": ""}
    labels = [(w, p) for w, p in refs if not w.startswith("the place")]
    has = lambda start: any(w.startswith(start) for w, _ in labels)  # noqa: E731
    keys = ["empty", "no_text"] if place else [
        "contact_ok", *(["hands_ok"] if people or product else []), *(["product_match"] if product and has("the product") else []),
        *(["size_ok"] if product and size else []), *(["same_face"] if people and has("the face") else []),
        *(["same_scene"] if has("the shot before") else []), *([] if engraving else ["no_text"])]
    intro = "The first image is a generated photo to check. "
    if labels:
        intro += "The other images are references, in this order: " + "; ".join(f"{n}. {w}" for n, (w, _) in enumerate(labels, 1)) + ". "
    answer = await _look(t, sid, _ask_json(intro, {k: QUESTIONS[k][0].format(thing=thing, size=size) for k in keys}), [image, *(p for _, p in labels)])
    if answer.get("_skipped"):
        out = {"badges": [["warn", f"Not checked: {answer['_skipped']}"]], "retry": False, "reason": ""}
    else:
        out = _verdict(answer, {k: QUESTIONS[k][1] for k in keys}, {k for k in keys if QUESTIONS[k][2]}, "Picture check passed")
    if product and not place and not has("the product"):
        out["badges"].append(["warn", "No product photos, so the product was not compared"])
    if engraving:
        a = await _look(t, sid, READ.format(thing=thing), [image])
        if a.get("_skipped"):
            out["badges"].append(["warn", f"Engraving not checked: {a['_skipped']}"])
        elif engraving_matches(str(a.get("text", "")), engraving):
            out["badges"].append(["ok", "Engraving reads correctly"])
        else:
            out["badges"].append(["bad", f'Engraving reads "{a.get("text", "")}"'[:160]])
            out.update(retry=True, wrong_text=True, fix=(out.get("fix", "") + " the engraving was spelled wrong.").strip(), reason=(out["reason"] + " The engraving is spelled wrong.").strip())
    return out


async def check_clip(t, sid: str, frames: list[Path], *, thing: str, refs: list[Path] = (), engraving: dict | None = None) -> dict:
    """Check the start, middle and end of a clip. refs: product photos, if the product is in it.
    engraving: the plan, if the clip shows the readable engraving; it must still be right at the end."""
    if not config.live_media():
        return {"badges": [["info", "Clip check skipped in dry run"]], "retry": False, "reason": ""}
    intro = f"The first {len(frames)} images are frames of one video clip in order: start, middle, end. "
    if refs:
        intro += f"The other images show the real {thing}. "
    answer = await _look(t, sid, _ask_json(intro, {k: q.format(thing=thing) for k, q in CLIP.items()}), [*frames, *refs])
    if answer.get("_skipped"):
        return {"badges": [["warn", f"Clip not checked: {answer['_skipped']}"]], "retry": False, "reason": ""}
    out = _verdict(answer, CLIP_BAD, set(CLIP), "Clip check passed (3 frames)")
    if engraving and frames:
        a = await _look(t, sid, READ.format(thing=thing), [frames[-1]])
        if a.get("_skipped"):
            out["badges"].append(["warn", f"Engraving not checked: {a['_skipped']}"])
        elif engraving_matches(str(a.get("text", "")), engraving):
            out["badges"].append(["ok", "Engraving still reads correctly"])
        else:
            out["badges"].append(["bad", f'Engraving reads "{a.get("text", "")}"'[:160]])
            out.update(retry=True, wrong_text=True, fix=(out.get("fix", "") + " the engraved text changed.").strip(),
                       reason=(out["reason"] + " The engraving changes in the clip.").strip())
    return out
