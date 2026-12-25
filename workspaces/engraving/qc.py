"""Automatic checks on each scene picture before the owner sees it, with a cheap Gemini vision call.

- engraving scene: read the text and compare it with the engraving (case and punctuation ignored); a mismatch makes the
  picture regenerate, at most twice, then it is flagged.
- every scene with the strap: does it match the product photos, and is it attached and shaped naturally? Shown as a
  badge; only an obvious failure (missing buckle, not attached, duplicated buckle) regenerates.
- every other scene: any readable text or logo? Shown as a badge.
Every call is written to the cost ledger. In dry run nothing is called."""
from pathlib import Path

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
