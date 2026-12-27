"""ugc_story: products, templates, the plan and its rules, the critic, your own footage, the bible, the checks of pictures and
clips, the hook, captions, end card and sounds, and a free test video per template. Google is always replaced."""
import array
import base64
import copy
import io
import json
import math
import random
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app import ai, config, editor, endcard, flows, freecut, media, prices, timeline, tts, vision
from tests.test_app import E, H, client, decide, post, store  # noqa: F401
from tests.test_story_gift import act, settle, waiting
from tests.test_video import jpg  # noqa: F401
from workspaces.engraving import catalog, compliance, critic, experiments, footage, qc, realism
from workspaces.engraving.bots import STYLES
from workspaces.engraving.styles.ugc_story import recipe, rules

STYLE, SPEC = STYLES["ugc_story"], STYLES["ugc_story"].spec
PRODUCTS = {p["id"]: catalog.normal(p) for p in catalog.yaml.safe_load(catalog.EXAMPLE.read_text(encoding="utf-8"))}
TEMPLATES = ["gift_story", "everyday_carry", "maker_process"]


def example(name="gift_story", mode="full"):
    made = json.loads((STYLE.folder / "examples" / f"{name}.json").read_text(encoding="utf-8"))
    made.pop("written_for")
    return rules.normalize(made, SPEC, {k: made[k] for k in rules.VARIANT}, mode)


def errors(p, product=None, real=(), recent=()):
    assert STYLE.validate(p) == []
    return " ".join(rules.check(p, SPEC, product or PRODUCTS[p["product_id"]], {k: p[k] for k in rules.VARIANT}, list(recent), list(real))[0])


def shot(p, sid):
    return next(s for _, s in rules.shots(p) if s["id"] == sid)


# ---- the plan rules ----
@pytest.mark.parametrize("mode", ["full", "lean", "stills_only"])
@pytest.mark.parametrize("name", TEMPLATES)
def test_example_plans_pass_and_fit_the_length(name, mode):
    p = example(name, mode)
    assert errors(p) == ""
    rows = rules.lengths(p, SPEC)
    assert 24.9 <= rules.total_seconds(rows, SPEC) <= 35
    assert all(abs(sum(s["seconds"] for s in r["shots"]) - r["seconds"]) < 0.02 and min(s["seconds"] for s in r["shots"]) >= 0.8 for r in rows)
    clips = [s["id"] for _, s in rules.shots(p) if s["source"] == "ai_clip"]
    assert len(clips) <= {"full": 2, "lean": 1, "stills_only": 0}[mode]


@pytest.mark.parametrize("name", TEMPLATES)
def test_a_dry_run_never_gets_stuck_on_the_example(name):
    made = json.loads((STYLE.folder / "examples" / f"{name}.json").read_text(encoding="utf-8"))
    kind = made.pop("written_for")
    for product in PRODUCTS.values():
        if product["category"] not in SPEC["templates"][name]["categories"]:
            continue
        for limits in ({}, {"engraving_max_chars": 5, "engraving_lines": 1}):
            v = {**{k: made[k] for k in rules.VARIANT}, "product_id": product["id"]}
            p = rules.normalize(made, SPEC, v, "lean")
            found, warnings = rules.check(p, SPEC, {**product, **limits}, v, [], [], kind)
            assert found == [] and (not limits or any("at most 5" in w for w in warnings)), (product["id"], found)
            if limits:  # a plan written by the AI has to respect the product
                assert any("at most 5" in x for x in rules.check(p, SPEC, {**product, **limits}, v, [], [])[0])


def test_clothes_change_only_with_the_location():
    p = example()
    shot(p, "B6a")["people"][1]["look"] = "desk_day"  # he sits in the kitchen in his office shirt ...
    assert "wears another look than in B6a" in errors(p)  # ... and wears the sweatshirt there in the next shot
    p = example()
    shot(p, "B7a")["people"][0]["look"] = "pyjamas"
    assert 'the look "pyjamas" of the receiver is not in the bible' in errors(p)
    p = example()
    shot(p, "B7a")["location"] = "moon"
    assert 'the location "moon" is not in the bible' in errors(p)


@pytest.mark.parametrize("motion, what", [
    ("He buckles the strap on.", "putting on"), ("He puts the new watch on his wrist.", "putting on"), ("She fastens the collar.", "putting on"),
    ("She pours coffee into the tumbler.", "liquids"), ("She hands him the box.", "handing"), ("She gives him the gift.", "handing"),
    ("He unwraps the paper.", "unwrapping"), ("The laser engraves a name.", "laser"), ("He spins the wallet.", "spinning"),
    ("He wipes a tear from his cheek, his hand on his face.", "face"), ("She reads the text on her phone screen.", "screens")])
def test_ai_clips_refuse_what_video_models_get_wrong(motion, what):
    p = example()
    shot(p, "B7a")["motion"] = motion
    text = errors(p)
    assert "an AI clip cannot show" in text and what in text


@pytest.mark.parametrize("motion", [
    "He laughs and looks up. Slow push-in.", "She slowly lifts the tumbler and smiles.", "He glances at his wrist and nods.", "She turns her head.",
    "She slowly lifts the lid of the box.", "He laughs until he has tears in his eyes.", "She holds the wallet still. Gentle handheld sway.",
    "They sit at the breakfast table and smile."])
def test_ai_clips_allow_simple_actions(motion):
    assert critic.forbidden(motion) == []


def test_objects_do_not_jump_back_or_skip_a_state():
    p = example("maker_process")
    shot(p, "B3b")["shows_change"] = []  # blank -> engraved inside one beat, and nobody shows it
    assert "changes from blank to engraved inside one beat" in errors(p)
    p = example("maker_process")
    shot(p, "B4a")["props"][0]["state"] = "blank"
    assert "goes back from engraved (B3b) to blank" in errors(p)
    p = example()
    p["bible"]["props"][0]["states"] = ["closed", "untied", "open"]
    assert "jumps from closed (B6a) to open and skips untied" in errors(p)


def test_sources_text_beats_and_people():
    p = example()
    shot(p, "B4a").update(source="ai_still")
    assert "detail needs real_photo or real_clip" in errors(p)
    p = example()
    shot(p, "B4a")["footage_id"] = "photo:none.jpg"
    assert "there is no real_photo" in errors(p) and "there is no" not in errors(p, real=[{"id": "photo:none.jpg", "source": "real_photo"}])
    p = example()
    shot(p, "B5a")["image_prompt"] = shot(p, "B5a")["image_prompt"].replace("Umtausch", "Umtaush")
    assert "must contain the engraving line" in errors(p) and "quotes other text" in errors(p)
    p = example()
    shot(p, "B2a")["image_prompt"] += ' A mug says "BOSS".'
    assert "Only the engraving may be readable" in errors(p)
    p = example()
    p["beats"].pop(3)
    assert "The beats must be, in this order" in errors(p)
    p = example()
    p["beats"].pop(5)  # the gift moment is optional
    assert errors(p) == ""
    p = example()
    shot(p, "B3a")["people"].append({"role": "receiver", "look": "kitchen_morning"})
    assert "receiver does not belong in the beat discovery" in errors(p)


def test_viewer_texts_follow_the_product():
    p = example()
    p["beats"][7]["vo"] = "Das beste Armband für nur 19 €, unsere Kunden lieben es!"
    text = errors(p)
    assert all(x in text for x in ("no prices", "superlatives", "customers", "exclamation"))
    p = example("everyday_carry")
    p["beats"][3]["vo"] = "Der perfekte Becher, und die Geldbörse passt dazu."
    text = errors(p)
    assert "superlatives" in text and 'not about a "Geldbörse"' in text
    fixed = {**PRODUCTS["stilvan_tumbler_black"], "custom_allowed": False}
    p = example("everyday_carry")
    p["end_card"]["slogan"] = "Mit deinem Namen."
    assert "cannot choose their own text" in errors(p, fixed) and errors(p) == ""
    p["caption"] = "Schick uns deinen Becher #gravur"
    assert "switched off" in errors(p)
    p = example()
    seen = {"title": p["title"], "engraving": compliance.engraving_text(p), "hook_text": rules.hook_text(p)}
    assert all(x in errors(p, recent=[seen]) for x in ("engraving was used", "hook was used", "title was used"))


def test_missing_footage_is_always_listed():
    made = json.loads((STYLE.folder / "examples" / "maker_process.json").read_text(encoding="utf-8"))
    made.pop("written_for")
    made["missing_footage"] = []  # the AI forgot it
    p = rules.normalize(made, SPEC, {k: made[k] for k in rules.VARIANT}, "lean")
    assert [m["for_shot"] for m in p["missing_footage"]] == ["B1a", "B2a", "B3a", "B3b", "B4a"] and STYLE.validate(p) == []


def test_hook_line_round_trip():
    words = example()["hook_words"]
    assert recipe.hook_line(words) == "Du suchst ein *Geschenk* _für ihn_ und hast *keine Idee?*"
    assert recipe.hook_words(recipe.hook_line(words)) == words


# ---- products, templates and the picker ----
def test_catalog_keeps_old_straps_and_checks_new_products(client):
    old = catalog.normal({"id": "a_b", "name": "Alt", "fit": "20 mm", "colour": "c", "leather": "l", "buckle": "b", "stitching": "s", "inner_side": "i"})
    assert catalog.problems(old) == [] and old["category"] == "strap" and old["handling"] and old["custom_allowed"]
    body = dict(id="my_wallet", category="wallet", name="Geldbörse", colour="black", leather="cowhide", size_mm=[110, 90, 15],
                engrave_surface="front", engrave_look="burned in", handling="held in one palm", engraving_max_chars=20, engraving_lines=1)
    post(client, f"ws/{E}/catalog/products", body)
    saved = catalog.product(store().files / "catalog", "my_wallet")
    assert saved["size_mm"] == [110, 90, 15] and saved["engrave_look"] == "burned in" and "110 x 90 x 15 mm" in catalog.describe(saved)
    post(client, f"ws/{E}/catalog/products", {**body, "size_mm": []}, 422)
    post(client, f"ws/{E}/catalog/products", {**body, "handling": ""}, 422)
    post(client, f"ws/{E}/catalog/products", {**body, "category": "car"}, 422)
    post(client, f"ws/{E}/catalog/products", {**body, "apple_watch": True}, 422)
    base = store().files / "catalog"
    assert "my_wallet" in [p["id"] for p in catalog.usable(base)]
    assert {p["category"] for p in catalog.usable(base, categories=("strap",))} == {"strap"}  # what story_gift sees


def test_picker_rotates_templates_and_fits_product_and_cast():
    rng, history, kinds = random.Random(3), [], {c["id"]: c["kind"] for c in catalog.DEMO_CASTS}
    for _ in range(40):
        v, _ = experiments.pick(SPEC, history, catalog.DEMO_CASTS, list(PRODUCTS.values()), rng)
        t = SPEC["templates"][v["template"]]
        assert v["angle"] in t["angles"] and PRODUCTS[v["product_id"]]["category"] in t["categories"]
        assert SPEC["compat"]["angle_cast"].get(v["angle"]) in (None, kinds[v["cast_id"]])
        ctx = {"variant": v, "cast_kinds": kinds, "product_kinds": {k: p["category"] for k, p in PRODUCTS.items()},
               "laser_products": list(PRODUCTS)}
        assert recipe.check_variant(ctx, {}) == []
        history.append(v)
    assert {v["template"] for v in history[:3]} == set(TEMPLATES) and "template" in experiments.table(history)
    collar = {**PRODUCTS["stilvan_wallet_cognac"], "id": "collar", "category": "pet_collar"}
    assert experiments.pick(SPEC, [], catalog.DEMO_CASTS, [collar], rng)[0]["template"] == "maker_process"
    assert "template" not in experiments.pick(STYLES["story_gift"].spec, [], catalog.DEMO_CASTS, [PRODUCTS["stilvan_cognac_20"]], rng)[0]


# ---- the critic ----
def test_the_critic_fixes_risky_shots_for_free():
    p = example()
    shot(p, "B7a")["motion"] = "He buckles the strap on."
    shot(p, "B6a")["image_prompt"] = "The gift-giver hands him the box. They sit at the table."
    shot(p, "B2b")["image_prompt"] = "Close view of the old strap on the receiver's right wrist, which rests on the desk."
    fixed, changes = critic.repair(p, PRODUCTS["stilvan_cognac_20"])
    assert {c["shot_id"] for c in changes} == {"B2b", "B6a", "B7a"} and all(c["problem"] and c["fix"] for c in changes)
    assert "already wears the watch" in shot(fixed, "B7a")["motion"] and "hands him" not in shot(fixed, "B6a")["image_prompt"]
    assert "left wrist" in shot(fixed, "B2b")["image_prompt"] and errors(fixed) == "" and critic.repair(fixed, PRODUCTS["stilvan_cognac_20"]) == (fixed, [])
    p = example("everyday_carry")
    shot(p, "B3a")["motion"] = "She pours coffee into the tumbler."
    shot(p, "B1a")["image_prompt"] = "The gift-giver lifts the tumbler with her right hand and smiles."
    shot(p, "B2a")["image_prompt"] = "The tumbler with steam above it. The gift-giver holds it in her left hand."
    shot(p, "B5a")["image_prompt"] = "The tumbler and a sports bag."
    fixed, changes = critic.repair(p, PRODUCTS["stilvan_tumbler_black"])
    assert "closed tumbler" in shot(fixed, "B3a")["motion"] and "steam" not in shot(fixed, "B2a")["image_prompt"]
    assert "right hand" in shot(fixed, "B2a")["image_prompt"] and "stands upright" in shot(fixed, "B5a")["image_prompt"] and errors(fixed) == ""


def test_the_critic_leaves_good_plans_and_engravings_alone():
    for name in TEMPLATES:
        p = example(name)
        assert critic.repair(p, PRODUCTS[p["product_id"]]) == (p, [])
    p = example()
    shot(p, "B5a")["image_prompt"] = 'The strap lies flat, engraved: "Festgeschnallt fürs Leben." / "Kein Umtausch." It hands him joy to share.'
    fixed, _ = critic.repair(p, PRODUCTS["stilvan_cognac_20"])
    assert '"Festgeschnallt fürs Leben." / "Kein Umtausch."' in shot(fixed, "B5a")["image_prompt"]
    for people in ([], [{"role": "giver"}], [{"role": "giver"}, {"role": "receiver"}]):  # no fix brings a new problem
        for product in PRODUCTS.values():
            for what in [*critic.FORBIDDEN, "floating objects"]:
                safe = critic._instead(what, {"people": people}, product)
                assert critic.forbidden(safe) == [] and critic.still_problems(safe) == [], safe


def test_a_broken_critic_answer_changes_nothing():
    p, no = example(), lambda plan: STYLE.validate(plan)
    for answer in (None, [], {"findings": "x"}, {"findings": [1, {"shot_id": "B9a", "problem": "x"}, {"shot_id": "B2a"}]}):
        assert critic.merge(p, answer, no) == (p, [], [])


# ---- your own footage ----
def clip_bytes(tmp_path, seconds=6, size="640x360", name="own.mov"):
    path = tmp_path / name
    editor._run(["-f", "lavfi", "-i", f"testsrc=s={size}:d={seconds}:r=25", "-f", "lavfi", "-i", f"sine=d={seconds}", "-c:v", "libx264", "-preset",
                 "ultrafast", "-c:a", "aac", str(path)])
    return path.read_bytes()


def add_shot(c, data, code=200, **q):
    r = c.post(f"/api/ws/{E}/catalog/footage", params=q, content=data, headers=H)
    assert r.status_code == code, r.text
    return r.json()


def test_footage_library(client, tmp_path, jpg):
    video = clip_bytes(tmp_path)
    a = add_shot(client, video, kind="laser", shows="laser, top view", product_id="stilvan_cognac_20")
    assert a["file"].endswith(".mp4") and abs(a["seconds"] - 6) < 0.2 and a["orientation"] == "landscape"
    b = add_shot(client, jpg, kind="engraving", shows="finished engraving", engraving="Für immer /  Dein")
    assert b["file"].endswith(".jpg") and b["engraving"] == "Für immer / Dein" and footage.lines(b["engraving"]) == ("Für immer", "Dein")
    add_shot(client, jpg, 422, kind="engraving", shows="finished engraving")          # the text is missing
    add_shot(client, b"not a video", 422, kind="hands", shows="hands at work")
    add_shot(client, jpg, 422, kind="hands", shows="hands at work", product_id="nope")
    cat = client.get(f"/api/ws/{E}/catalog").json()
    assert [f["id"] for f in cat["footage"]] == [a["id"], b["id"]] and "laser" in cat["footage_kinds"]
    assert client.get(f"/api/ws/{E}/files/footage/{a['file']}").status_code == 200
    base = store().files / "catalog"
    assert [f["id"] for f in footage.for_product(PRODUCTS["stilvan_cognac_20"], base)] == [a["id"], b["id"]]
    assert [f["id"] for f in footage.for_product(PRODUCTS["stilvan_wallet_cognac"], base)] == [b["id"]]
    assert sorted(p.name for p in (store().files / "footage").iterdir()) == sorted([a["file"], b["file"], "footage.yaml"])  # no leftovers
    post(client, f"ws/{E}/catalog/footage/{a['id']}/remove", {})
    post(client, f"ws/{E}/catalog/footage/{a['id']}/remove", {}, 404)
    assert not (store().files / "footage" / a["file"]).exists()


def test_real_shots_must_fit_and_must_be_used():
    laser = {"id": "laser-1", "source": "real_clip", "kind": "laser", "engraving": "", "seconds": 5.0, "orientation": "portrait"}
    hands = {**laser, "id": "hands-1", "kind": "hands"}
    p = example("maker_process")
    assert "B3a: use the real shot of the kind laser" in errors(p, real=[laser]) and errors(p, real=[hands]) == ""
    shot(p, "B3a")["footage_id"] = shot(p, "B3b")["footage_id"] = "laser-1"
    assert errors(p, real=[laser]) == ""
    starts = rules.clip_starts(p, SPEC, [laser])
    assert starts["B3a"] == 0 and starts["B3b"] > 1  # the second shot goes on where the first one stopped
    shot(p, "B3b")["footage_id"] = "hands-1"
    assert "needs a real shot of the kind laser, not hands" in errors(p, real=[laser, hands])
    done = {**laser, "id": "engraving-1", "source": "real_photo", "kind": "engraving", "engraving": "Für immer / Dein"}
    p = example()
    assert 'use its text "Für immer / Dein"' in errors(p, real=[done])
    shot(p, "B5a").update(source="real_photo", footage_id="engraving-1")
    assert 'shows the engraving "Für immer / Dein"' in errors(p, real=[done])
    same = {**done, "engraving": "festgeschnallt fürs leben / kein umtausch"}
    seen = {"title": "x", "engraving": compliance.engraving_text(p), "hook_text": "y"}
    assert errors(p, real=[same], recent=[seen]) == ""  # a real engraving may come back in another video


# ---- the bible ----
def prompt_of(p, sid, refs=(), **k):
    beat, s = next((b, s) for b, s in rules.shots(p) if s["id"] == sid)
    return realism.story_prompt(s, p, catalog.DEMO_CASTS[0], PRODUCTS[p["product_id"]], list(refs), **k)


def test_every_prompt_gets_clothes_place_objects_and_scale():
    p = example()
    b7, b8, b2 = prompt_of(p, "B7a"), prompt_of(p, "B8a"), prompt_of(p, "B2a")
    for text in (b7, b8):  # same place: same clothes, light and time in both
        assert "wears exactly this: navy crew-neck sweatshirt" in text and "window light from the left" in text and "Time of day: morning" in text
    assert "light blue shirt" in b2 and "navy crew-neck sweatshirt." not in b2.split("wears exactly this")[1]
    assert "gift box, fits in one hand: open." in b7 and "Nothing floats" in b7 and "always on the left wrist" in b8
    assert realism.OLD_STRAP in b2 and realism.OLD_STRAP not in b8 and realism.STRAP_RULES in b8 and realism.STRAP_RULES not in b7
    assert "navy-blue crew-neck sweatshirt" not in b2 and "trimmed beard" in b2  # the cast description's own clothes are left out
    assert "lies flat on a table" not in b8 and "lies flat on a table" in b7      # a strap that is worn does not lie on a table
    for cast in catalog.DEMO_CASTS:
        for person in cast["people"]:
            rest = realism.CLOTHES.sub("", person["description"])
            assert "hair" in rest or "buzz cut" in rest, rest
            assert not any(x in rest for x in ("sweater", "shirt", "hoodie", "jacket")), rest
    assert "35 mm phone camera" in b7 and realism.NO_TEXT in b7 and "exact watch strap" in b7
    engraved = prompt_of(p, "B5a", engraving=True)
    assert realism.NO_TEXT not in engraved and 'exactly: "Festgeschnallt fürs Leben." / "Kein Umtausch."' in engraved
    cup = prompt_of(example("everyday_carry"), "B1a")
    assert "90 x 90 x 260 mm" in cup and "1.4 times the length of an adult hand" in cup and "strap" not in cup and "exact tumbler" in cup


def test_references_are_numbered_and_fit_the_limit(tmp_path):
    base, product = tmp_path / "catalog", copy.deepcopy(PRODUCTS["stilvan_cognac_20"])
    (base / product["id"]).mkdir(parents=True)
    product["photos"] = [{"file": f"p{i}.jpg", "kind": "outer", "rank": i} for i in range(4)]
    cast = copy.deepcopy(catalog.DEMO_CASTS[0])
    for person in cast["people"]:
        person.update(front=f"{person['key']}-f.jpg", half=f"{person['key']}-h.jpg")
    for name in ("giver-f.jpg", "receiver-f.jpg", "giver-h.jpg", "room.jpg", "before.jpg", *(f"catalog/{product['id']}/p{i}.jpg" for i in range(4))):
        (tmp_path / name).write_bytes(b"x")
    s = shot(example(), "B8b")
    refs = realism.story_references(s, cast, product, base, 6, tmp_path / "room.jpg", tmp_path / "before.jpg")
    assert [p.name for _, p in refs] == ["p0.jpg", "p1.jpg", "giver-f.jpg", "receiver-f.jpg", "room.jpg", "before.jpg"]
    text = realism.story_prompt(s, example(), cast, product, refs)
    assert "1. the product; 2. the product; 3. the face and hair of the gift-giver; 4. the face and hair of the receiver; 5. the place; 6. the shot before" in text
    assert [w for w, _ in realism.story_references(shot(example(), "B2a"), cast, product, base, 6)] == ["the face and hair of the receiver"]


# ---- a run ----
def to_video(c, rid):
    """Approve the places, the shots and the clips."""
    r = settle(c, rid)
    for step in ("ok_places", "ok_shots", "ok_clips"):
        assert waiting(r) == step, r["steps"]
        board = r["steps"][step]["output"]["board"]
        if any(not b["approved"] and "approve" in b["actions"] for b in board):
            decide(c, rid, code=409)
        for b in board:
            if "approve" in b["actions"]:
                act(c, rid, b["id"], "approve", approved=True, what=b["kind"])
        decide(c, rid)
        r = settle(c, rid)
    return r


def test_own_clips_and_the_boards(client, monkeypatch, tmp_path, jpg):
    """A maker video with a real laser clip and a real engraving: they are used, and the engraving's text becomes the script's."""
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(httpx, "AsyncClient", None)
    build = editor.build
    monkeypatch.setattr(editor, "build", lambda *a, **k: build(*a, **{**k, "preview": True}))
    laser = add_shot(client, clip_bytes(tmp_path, 9, "360x640"), kind="laser", shows="laser, top view", product_id="stilvan_wallet_cognac")
    done = add_shot(client, jpg, kind="engraving", shows="finished engraving", engraving="Für Papa / Danke")
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "maker_process", "cost_mode": "lean"}})["id"]
    settle(client, rid)
    decide(client, rid, angle="maker", engraving_tone="warm", occasion="none", product_id="stilvan_wallet_cognac")
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and r["ctx"]["plan_errors"] == [], r["ctx"].get("plan_errors")
    p = r["ctx"]["plan"]
    assert p["engraving"] == {"line1": "Für Papa", "line2": "Danke"} and "Für Papa Danke" in p["beats"][4]["vo"]
    assert shot(p, "B3a")["footage_id"] == shot(p, "B3b")["footage_id"] == laser["id"] and shot(p, "B5a")["footage_id"] == done["id"]
    decide(client, rid)
    r = settle(client, rid)
    assert [b["id"] for b in r["steps"]["ok_places"]["output"]["board"]] == ["street_day"]  # the workbench is only real footage
    act(client, rid, "street_day", "regenerate", prompt='A street with a sign "Bar".')
    assert "without quoted text" in settle(client, rid)["ctx"]["problems"]["street_day"]
    r = act(client, rid, "street_day", "regenerate", prompt="A narrow old street with a brick wall.")
    assert "brick wall" in r["ctx"]["places"]["street_day"]["final_prompt"]
    act(client, rid, "street_day", "approve", approved=True)
    decide(client, rid)
    r = settle(client, rid)
    board = {b["id"]: b for b in r["steps"]["ok_shots"]["output"]["board"]}
    assert board["B3a"]["kind"] == "clip" and board["B3a"]["actions"] == ["clip_set"] and board["B3b"]["clip_in"] > board["B3a"]["clip_in"] == 0
    assert board["B5a"]["actions"] == [] and "Still to film" in board["B4a"]["badges"][0][1] and "dark wool coat" in board["B6a"]["note"]
    assert "brick wall" in r["ctx"]["shots"]["B6a"]["final_prompt"] and r["ctx"]["shots"]["B6a"]["refs"] == ["the place"]
    r = act(client, rid, "B3a", "clip_set", clip_in=99)
    assert r["ctx"]["shots"]["B3a"]["clip_in"] == board["B3a"]["clip_max"]
    act(client, rid, "B3a", "clip_set", clip_in=1.5)
    act(client, rid, "B6a", "regenerate", prompt='The gift-giver holds a card that says "Hi".')
    assert "Only the engraving may be readable" in settle(client, rid)["ctx"]["problems"]["B6a"]
    act(client, rid, "B6a", "approve", approved=True)
    post(client, f"ws/{E}/catalog/footage/{laser['id']}/remove", {})  # the run keeps its own copy
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_clips" and "skipped in dry run" in r["steps"]["ok_clips"]["output"]["board"][0]["badges"][0][1]
    act(client, rid, "B6a", "regenerate", what="clip", motion="She puts the wallet into her bag, quickly.")
    assert "an AI clip cannot show" in settle(client, rid)["ctx"]["problems"]["B6a"]
    act(client, rid, "B6a", "approve", approved=True, what="clip")
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_video", r["steps"]
    assert "No sound file for: laser_hum" in " ".join(r["steps"]["ok_video"]["output"]["warnings"])
    clips = [i for i in timeline.load(store().files / "videos" / str(rid))["items"] if i["kind"] == "clip"]
    assert [i["id"] for i in clips][-1] == "end" and len(clips) == 4 and clips[0]["in"] == 45 and store().video_spent() == 0


def test_a_paid_maker_video_waits_for_real_laser_footage(client, monkeypatch, tmp_path):
    monkeypatch.setitem(SPEC, "dry_run_only", False)
    monkeypatch.setattr(config, "text_model", lambda: "test-model")
    start = lambda: settle(client, post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "maker_process", "cost_mode": "lean"}})["id"])  # noqa: E731
    assert "needs a real clip of the laser" in start()["steps"]["pick"]["output"]["Stopped"]
    add_shot(client, clip_bytes(tmp_path, 3), kind="laser", shows="laser, top view", product_id="stilvan_wallet_cognac")
    r = start()
    assert waiting(r) == "ok_variant" and r["ctx"]["variant"]["product_id"] == "stilvan_wallet_cognac"
    decide(client, r["id"], product_id="stilvan_cognac_20", angle="maker", engraving_tone="warm", occasion="none", code=409)


def paid_world(client, monkeypatch, jpg, answers, mode="lean", mute=()):
    """Everything that costs money is replaced by a stand-in that remembers what it was asked. answers(shot, prompt, number of the
    question) -> what the vision model finds wrong. mute: numbers of the clips with sound in which nobody speaks."""
    buf, seen, now = io.BytesIO(), {"pictures": [], "checks": [], "clips": [], "lines": []}, {}
    Image.new("RGB", (64, 112), "brown").save(buf, "JPEG")

    async def image(prompt, photos):
        seen["pictures"].append((prompt, len(photos)))
        return buf.getvalue()

    async def video(picture, prompt, seconds, resolution, model, *, audio=False, job=None, note=None):
        seen["clips"].append((prompt, seconds, audio))
        spoken = ["-f", "lavfi", "-i", "sine=f=300:d=4,adelay=600,apad", "-shortest", "-c:a", "aac"] if audio and len(seen["clips"]) not in mute else []
        editor._run(["-f", "lavfi", "-i", f"testsrc=s=360x640:d={seconds}:r=24", *spoken, "-c:v", "libx264", "-preset", "ultrafast", str(store().files / "stand-in.mp4")])
        return (store().files / "stand-in.mp4").read_bytes(), 0.25

    async def speak(text, out, style, rate=15.0):
        seen["lines"].append(text)
        tts.stub(text, out, rate)
        return config.CALL_PRICES["tts"]

    async def look(prompt, images):
        seen["checks"].append((now["sid"], prompt, len(images)))
        n = sum(sid == now["sid"] for sid, *_ in seen["checks"])
        return answers(now["sid"], prompt, n), 0.001, 100, 10
    ask = qc._ask

    async def named(t, sid, prompt, images):
        now["sid"] = sid
        return await ask(t, sid, prompt, images)
    monkeypatch.setattr(media, "create_image", image)
    monkeypatch.setattr(media, "create_video", video)
    monkeypatch.setattr(tts, "speak", speak)
    monkeypatch.setattr(vision, "ask", look)
    monkeypatch.setattr(qc, "_ask", named)
    monkeypatch.setattr(httpx, "AsyncClient", None)  # nobody is called
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(config, "text_model", lambda: "")
    monkeypatch.setattr(config, "VIDEO_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setitem(SPEC, "dry_run_only", False)
    monkeypatch.setitem(SPEC["templates"]["maker_process"], "needs_footage", False)
    for kind in ("outer", "buckle"):
        client.post(f"/api/ws/{E}/catalog/products/stilvan_cognac_20/photos?kind={kind}", content=jpg, headers=H)
    cast = {**copy.deepcopy(catalog.DEMO_CASTS[0]), "status": "approved"}
    for person in cast["people"]:
        person.update(front=f"{person['key']}-front.jpg", half="", front_ok=True, half_ok=True)
        (store().files / person["front"]).write_bytes(buf.getvalue())
    store().save_cast(cast)
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": mode}})["id"]
    r = settle(client, rid)
    assert "A paid video costs about $" in r["steps"]["ok_variant"]["output"]["context"], r["steps"]
    decide(client, rid, angle="partner_funny", engraving_tone="funny", occasion="none", product_id="stilvan_cognac_20")
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and seen["pictures"] == [], r["steps"]
    decide(client, rid)
    return rid, seen, settle(client, rid)


def good(prompt, **wrong):
    """The answer of a vision model that finds nothing, except for what is named."""
    if prompt.startswith("Read the text"):
        return {"text": "Festgeschnallt fürs Leben / Kein Umtausch", "readable": True}
    return {**{k: True for k in [*qc.QUESTIONS, *qc.CLIP] if f'"{k}"' in prompt}, "problems": "", **wrong}


def test_the_paid_path_checks_everything_and_tries_once_more(client, monkeypatch, jpg):
    def answers(sid, prompt, n):
        if sid == "sofa_evening" or sid == "desk_day" and n == 1:
            return good(prompt)
        if sid == "kitchen_morning" and n == 1:
            return good(prompt, empty=False, problems='A man holds a sign "BOSS".')
        if sid == "B2a":
            return good(prompt, hands_ok=False, problems="Six fingers on the left hand.")
        if sid == "B5a" and prompt.startswith("Read the text"):
            return {"text": "Festgeschnalt fürs Lebn", "readable": True}
        if sid == "B7a" and prompt.startswith("The first 3 images"):
            return good(prompt, nothing_appears=n > 2, problems="" if n > 2 else "The box vanishes.")
        return good(prompt)
    build = editor.build
    monkeypatch.setattr(editor, "build", lambda *a, **k: build(*a, **{**k, "preview": True}))
    rid, seen, r = paid_world(client, monkeypatch, jpg, answers)
    assert waiting(r) == "ok_places" and len(seen["pictures"]) == 5  # four places, one of them twice
    assert all(n == 0 and realism.EMPTY_ROOM in text for text, n in seen["pictures"])
    again = [text for text, _ in seen["pictures"] if "The last try had this mistake" in text]
    assert len(again) == 1 and "the place is not empty" in again[0] and "BOSS" not in again[0]  # only our own words get into a prompt
    for b in r["steps"]["ok_places"]["output"]["board"]:
        assert ["ok", "Picture check passed"] in b["badges"]
        act(client, rid, b["id"], "approve", approved=True)
    decide(client, rid)
    r = settle(client, rid)

    assert waiting(r) == "ok_voice" and len(seen["lines"]) == 8, r["steps"]
    act(client, rid, "B4", "line", text="Jetzt nur 19 €.")
    assert "price" in settle(client, rid)["ctx"]["problems"]["B4"].lower()
    r = act(client, rid, "B4", "line", text="Echtes Leder, und innen Platz für ein kleines Geheimnis.")
    assert seen["lines"][8:] == ["Echtes Leder, und innen Platz für ein kleines Geheimnis."] and r["ctx"]["plan"]["beats"][3]["vo"] == seen["lines"][8]
    decide(client, rid)
    r = settle(client, rid)

    made, board = r["ctx"]["shots"], {b["id"]: b for b in r["steps"]["ok_shots"]["output"]["board"]}
    assert waiting(r) == "ok_shots" and made["B4a"]["real"].startswith("photo:")
    assert made["B2b"]["refs"] == ["the face and hair of the receiver", "the place", "the shot before this one in the same place"]
    assert made["B7a"]["refs"] == ["the product", "the product", "the face and hair of the receiver", "the place", "the shot before this one in the same place"]
    assert len(seen["pictures"]) == 5 + 9 + 2 and made["B2a"]["tries"] == made["B5a"]["tries"] == 2 and made["B3a"]["tries"] == 1
    assert "Six fingers" in made["B2a"]["flag"] and board["B2a"]["badges"][-1][0] == "bad" and not made["B2a"]["approved"]
    assert "the app wrote it on your product photo" in board["B5a"]["badges"][0][1] and made["B5a"]["flag"] == ""
    with Image.open(store().files / made["B5a"]["file"]) as im:
        assert im.size == endcard.SIZE
    questions = {sid: prompt for sid, prompt, _ in seen["checks"] if not prompt.startswith("Read")}
    assert '"same_face"' in questions["B2b"] and '"same_scene"' in questions["B2b"] and '"product_match"' not in questions["B2b"]
    assert '"product_match"' in questions["B8a"] and "watch strap" in questions["B8a"] and '"no_text"' not in questions["B5a"]
    decide(client, rid, code=409)
    for b in board.values():
        if "approve" in b["actions"]:
            act(client, rid, b["id"], "approve", approved=True)
    assert seen["clips"] == []  # no clip is paid before every picture is approved
    decide(client, rid)
    r = settle(client, rid)

    assert waiting(r) == "ok_clips" and len(seen["clips"]) == 2, r["steps"]
    assert "something appears or disappears" in seen["clips"][1][0] and "vanishes" not in seen["clips"][1][0] and seen["clips"][0][2] is False
    b7 = r["steps"]["ok_clips"]["output"]["board"][0]
    assert b7["badges"] == [["ok", "Clip check passed (3 frames)"]] and b7["made"]["cost"] == 0.25 and b7["clip_in"] == 0.5
    frames = [(n, prompt) for sid, prompt, n in seen["checks"] if prompt.startswith("The first 3 images")]
    assert [n for n, _ in frames] == [5, 5] and "start, middle, end" in frames[0][1]  # 3 frames and 2 product photos
    decide(client, rid, code=409)
    act(client, rid, "B7a", "approve", approved=True, what="clip")
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_video", r["steps"]
    price = config.CALL_PRICES
    assert abs(store().run_cost(rid) - (16 * price["image"] + 9 * price["tts"] + 2 * 0.25 + 0.001 * len(seen["checks"]))) < 1e-6
    decide(client, rid)
    r = settle(client, rid)
    assert r["status"] == "done" and store().outbox()[0]["file"] == r["ctx"]["video"]


def test_no_money_for_a_second_clip_shows_the_first_one(client, monkeypatch, jpg):
    rid, seen, r = paid_world(client, monkeypatch, jpg, lambda sid, prompt, n: good(prompt, **({"face_same": False} if "The first 3" in prompt else {})))
    for step in ("ok_places", "ok_voice", "ok_shots"):
        assert waiting(r) == step, r["steps"]
        for b in r["steps"][step]["output"]["board"]:
            if "approve" in b["actions"]:
                act(client, rid, b["id"], "approve", approved=True)
        if step == "ok_shots":  # room for one clip, not for two
            cost = recipe.offer(r["ctx"], flows.Tools(flows.bots.ALL[E], flows.bots.ALL[E].bot("ugc_story"), rid), "B7a")["cost"]
            post(client, f"ws/{E}/video-settings", {"budget": round(store().video_spent() + cost + 0.02, 3), "cost_mode": "lean"})
            monkeypatch.setattr(media, "create_video", paid_more(media.create_video, cost))
        decide(client, rid)
        r = settle(client, rid)
    assert waiting(r) == "ok_clips" and len(seen["clips"]) == 1, r["steps"]
    assert "A face changes" in r["ctx"]["shots"]["B7a"]["clip_flag"] and "Tried 1 time" in r["ctx"]["shots"]["B7a"]["clip_flag"]


def paid_more(video, cost):
    async def make(*a, **k):
        return (await video(*a, **k))[0], cost
    return make


def test_too_little_money_for_clips_can_go_on_with_pictures(client, monkeypatch, jpg):
    rid, seen, r = paid_world(client, monkeypatch, jpg, lambda sid, prompt, n: good(prompt))
    for step in ("ok_places", "ok_voice", "ok_shots"):
        for b in r["steps"][step]["output"]["board"]:
            if "approve" in b["actions"]:
                act(client, rid, b["id"], "approve", approved=True)
        if step == "ok_shots":
            post(client, f"ws/{E}/video-settings", {"budget": round(store().video_spent() + 0.02, 3), "cost_mode": "lean"})
        decide(client, rid)
        r = settle(client, rid)
    assert r["status"] == "blocked" and "stills_only" in r["steps"]["clips"]["output"]["Stopped"] and seen["clips"] == []
    monkeypatch.setattr(editor, "build", lambda segs, *a, **k: (_ for _ in ()).throw(ValueError(" ".join(s.kind for s in segs))))
    post(client, f"ws/{E}/runs/{rid}/retry", {"set": {"cost_mode": "stills_only"}})
    r = settle(client, rid)
    assert r["steps"]["ok_clips"]["status"] == "skipped" and "clip" not in r["steps"]["assemble"]["output"]["Error"]


def approve_until(client, rid, r, last):
    while waiting(r) != last:
        step = waiting(r)
        for b in r["steps"][step]["output"].get("board", []):
            if "approve" in b["actions"]:
                act(client, rid, b["id"], "approve", approved=True, what=b["kind"])
        decide(client, rid)
        r = settle(client, rid)
        assert r["status"] == "waiting", r["steps"]
    return r


def test_the_video_mode_moves_every_shot_and_the_person_speaks(client, monkeypatch, jpg):
    def answers(sid, prompt, n):
        if sid == "B5a" and prompt.startswith("Read the text") and n > 2:  # right in the picture, wrong in both clips
            return {"text": "Festgeschnalt", "readable": True}
        return good(prompt)
    rid, seen, r = paid_world(client, monkeypatch, jpg, answers, mode="video", mute=(1,))
    r = approve_until(client, rid, r, "ok_clips")
    board, made = {b["id"]: b for b in r["steps"]["ok_clips"]["output"]["board"]}, r["ctx"]["shots"]
    assert len(board) == len(r["ctx"]["plan"]["beats"]) == 8 and all(x["clip"].endswith(".mp4") for x in made.values())
    spoken = [c for c in seen["clips"] if c[2]]
    assert len(spoken) == 2 and all("Du suchst ein Geschenk" in c[0] and "No sound" not in c[0] for c in spoken) and "did not speak" in spoken[1][0]
    voice = r["ctx"]["voices"]["B1"]  # the sound of the clip replaced the narrator
    assert voice != made["B1a"]["narrator"] and 3.9 < voice["seconds"] < 4.4 and abs(made["B1a"]["clip_in"] - 0.45) < 0.05
    assert "clip_set" not in board["B1a"]["actions"] and "clip_set" in board["B2a"]["actions"]
    assert made["B4a"]["real"] and any("Only the camera moves" in c[0] for c in seen["clips"])
    assert made["B5a"]["keep_picture"] and board["B5a"]["file"] == made["B5a"]["file"]
    kept = {}
    monkeypatch.setattr(editor, "build", lambda segs, voices, *a, **k: (kept.update(segs=segs, voices=voices), (_ for _ in ()).throw(ValueError("stop")))[1])
    for b in board.values():
        act(client, rid, b["id"], "approve", approved=True, what="clip")
    decide(client, rid)
    settle(client, rid)
    assert [s.kind for s in kept["segs"]] == ["clip"] * 4 + ["still"] + ["clip"] * 3
    assert kept["voices"][0].file.name == voice["file"] and kept["segs"][0].clip_in == made["B1a"]["clip_in"]


def test_a_free_test_video_in_the_video_mode(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(httpx, "AsyncClient", None)  # nobody is called
    build = editor.build
    monkeypatch.setattr(editor, "build", lambda *a, **k: build(*a, **{**k, "preview": True}))
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "video"}})["id"]
    r = settle(client, rid)
    decide(client, rid, angle="partner_funny", engraving_tone="funny", occasion="none", product_id="stilvan_cognac_20", cast_id="cast_couple_30s_01")
    r = approve_until(client, rid, settle(client, rid), "ok_video")
    tl = timeline.load(store().files / "videos" / str(rid))
    assert len([i for i in tl["items"] if i["kind"] == "clip" and i["id"].startswith("shot-")]) == 8
    assert r["steps"]["ok_video"]["output"]["can_edit"] and 24 < media.probe(store().files / r["ctx"]["video"])[0] < 36
    assert store().run_cost(rid) == 0


@pytest.mark.parametrize("name", TEMPLATES)
def test_plans_for_the_video_mode(name):
    p = example(name, "video")
    assert errors(p) == "" and rules.total_seconds(rules.lengths(p, SPEC), SPEC) <= 35
    assert all(len(b["shots"]) == 1 or any(s["source"] == "real_clip" for s in b["shots"]) for b in p["beats"])
    assert not [s for b, s in rules.shots(p) if s["source"] == "ai_still" and b["role"] != "engraving"]
    assert [b["role"] for b, s in rules.shots(p) if rules.speaks(b, s)] == ([] if name == "maker_process" else ["hook"])


def test_the_video_mode_is_the_default(client, monkeypatch):
    assert SPEC["default_cost_mode"] == "video" and flows.bots.ALL[E].bot("ugc_story")["inputs"][1]["options"][0] == "video"
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "o")
    t = flows.Tools(flows.bots.ALL[E], flows.bots.ALL[E].bot("ugc_story"), 0)
    assert t.video_choice("video")["model"] == config.CHEAP_VIDEO_MODEL
    store().save_settings("_models", {"full": {"model": "alibaba/wan-3.0", "resolution": "720p"}})
    assert t.video_choice("video")["model"] == "alibaba/wan-3.0"


# ---- the end of a voice line ----
def tone(seconds, rate=24000, level=9000):
    return [int(level * math.sin(i * .08)) for i in range(int(seconds * rate))]


def test_a_voice_line_ends_without_a_click():
    rate = 24000
    raw = array.array("h", tone(1.0) + [0] * int(.1 * rate) + tone(.05) + [0] * int(.4 * rate) + [30000, -30000] * 60).tobytes()
    out = array.array("h", tts.tidy(raw, rate))
    assert 1.15 < len(out) / rate < 1.35 and max(out) < 10000  # the click is gone, a short last consonant stays
    assert not any(out[-int(.05 * rate):]) and max(map(abs, out[-int(.06 * rate):])) < 2500
    cut = array.array("h", tts.tidy(array.array("h", tone(1.0)).tobytes(), rate))  # speech that stops hard is faded out
    assert max(abs(a - b) for a, b in zip(cut, cut[1:])) < 1200 and cut[-1] == 0
    assert tts.tidy(bytes(4801), rate) == bytes(4800)


def test_a_voice_that_comes_as_a_wav_file_has_no_header_noise(tmp_path):
    sound = array.array("h", tone(.5)).tobytes()
    tts.write_wav(tmp_path / "a.wav", sound, 22050)
    data = (tmp_path / "a.wav").read_bytes() + b"LIST" + (26).to_bytes(4, "little") + b"x" * 26
    assert tts.pcm_of(data, 24000) == (sound, 22050) and tts.pcm_of(sound, 24000) == (sound, 24000)


@pytest.mark.parametrize("name, product", [("gift_story", "stilvan_cognac_20"), ("everyday_carry", "stilvan_tumbler_black"),
                                           ("maker_process", "stilvan_cognac_20")])
def test_dry_run_makes_a_video_for_every_template(client, monkeypatch, jpg, name, product):
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(httpx, "AsyncClient", None)  # nobody is called
    build = editor.build
    monkeypatch.setattr(editor, "build", lambda *a, **k: build(*a, **{**k, "preview": name != "gift_story"}))
    if name == "everyday_carry":  # two real photos: the plan uses them
        for kind in ("outer", "engraving"):
            assert client.post(f"/api/ws/{E}/catalog/products/{product}/photos?kind={kind}", content=jpg, headers=H).status_code == 200
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": name, "cost_mode": "lean"}})["id"]
    r = settle(client, rid)
    assert waiting(r) == "ok_variant" and r["ctx"]["variant"]["template"] == name, r["steps"]
    angle = SPEC["templates"][name]["angles"][0]
    wrong = {"gift_story": {"angle": "maker"}, "everyday_carry": {"angle": "partner_funny"}, "maker_process": {"angle": "self_treat"}}[name]
    fits = dict(angle=angle, engraving_tone="funny", occasion="none", cast_id="cast_couple_30s_01")
    if name != "everyday_carry":
        fits["product_id"] = product
    decide(client, rid, **{**fits, **wrong}, code=409)
    decide(client, rid, **fits)
    r = settle(client, rid)
    out = r["steps"]["ok_plan"]["output"]
    assert waiting(r) == "ok_plan" and r["ctx"]["plan_errors"] == [], r["steps"]
    assert any("To film for" in w for w in out["warnings"]) == (name != "everyday_carry")
    assert r["ctx"]["critic"] == {"changes": [], "open": []}
    assert any("written for a product of the kind wallet" in w for w in out["warnings"]) == (name == "maker_process")
    decide(client, rid, **{"B1.vo": "Nur heute für 19 €"}, code=409)
    clip = next(s["id"] for _, s in rules.shots(r["ctx"]["plan"]) if s["source"] == "ai_clip")
    decide(client, rid, **{f"{clip}.motion": "He buckles the strap on."}, code=409)
    decide(client, rid, hook="Mein *neuer* Hook", **{f"{clip}.motion": "Slow push-in; a small smile."})
    r = to_video(client, rid)
    assert waiting(r) == "ok_video", r["steps"]
    assert r["ctx"]["plan"]["hook_words"][1] == {"text": "neuer", "weight": "big"}
    seconds = media.probe(store().files / r["ctx"]["video"])[0]
    assert 24.5 <= seconds <= 35.5
    tl = timeline.load(store().files / "videos" / str(rid))
    shots = [i for i in timeline.shots_of(tl) if i["id"] != "end"]
    assert timeline.problems(tl) == [] and len(shots) == len(rules.shots(r["ctx"]["plan"])) == len(r["ctx"]["shots"])
    texts = " ".join(i["text"] for i in tl["items"] if i["kind"] == "text")
    assert "Szene nachgestellt" in texts and "stilvan.de" in texts and ("Uhr nicht enthalten" in texts) == (r["ctx"]["product"]["category"] == "strap")
    decide(client, rid)
    r = settle(client, rid)
    assert r["status"] == "done" and store().outbox() == [] and store().video_spent() == 0
    video = store().videos("ugc_story")[0]
    assert video["template"] == name and video["hook_text"] == "Mein neuer Hook"


def test_the_bot_stops_before_it_could_pay(client, monkeypatch):
    monkeypatch.setitem(SPEC, "dry_run_only", True)  # the lock still works when it is switched on again
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(httpx, "AsyncClient", None)
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "lean"}})["id"]
    r = settle(client, rid)
    assert "still locked for paid videos" in r["steps"]["brief"]["output"]["Stopped"] and store().run_cost(rid) == 0


def test_ai_plan_is_asked_again_with_what_is_wrong(client, monkeypatch):
    """The plan call itself, with a stand-in for the AI."""
    asked, good = [], json.loads((STYLE.folder / "examples" / "gift_story.json").read_text(encoding="utf-8"))
    good.pop("written_for")
    good["cast_id"] = "cast_couple_30s_01"
    shot(good, "B8a")["image_prompt"] = "The receiver buckles the strap around his wrist. He stands in the kitchen."  # the fixed rules repair this
    bad = copy.deepcopy(good)
    bad["beats"][7]["vo"] = "Nur 19 Euro."

    async def answer(system, content, *a, **k):
        asked.append((system, content))
        if system == critic.PROMPT:
            return json.dumps({"findings": [
                {"shot_id": "B2a", "problem": "The desk is too tidy.", "fix": "Add papers.", "image_prompt": "The receiver sits at a desk with papers. His left forearm rests on it."},
                {"shot_id": "B6a", "problem": "He may see the box too early.", "fix": "", "image_prompt": 'A sign says "Hallo" in the kitchen.'},
                {"shot_id": "B4a", "problem": "real photo", "fix": "", "image_prompt": "Something else entirely here."}]}), 900, 300
        return json.dumps(bad if len(asked) == 1 else good), 3000, 2500
    monkeypatch.setattr(ai, "ask_text", answer)
    monkeypatch.setitem(SPEC, "dry_run_only", False)
    monkeypatch.setattr(config, "text_model", lambda: "test-model")
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "lean"}})["id"]
    settle(client, rid)
    decide(client, rid, angle="partner_funny", engraving_tone="funny", occasion="none", cast_id="cast_couple_30s_01", product_id="stilvan_cognac_20",
           hook_type="question")
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and r["ctx"]["plan_errors"] == [], r["steps"]
    assert len(asked) == 3 and "no prices" in asked[1][1] and "problems_to_fix" in asked[1][1]  # plan, plan again, critic
    assert shot(r["ctx"]["plan"], "B2a")["image_prompt"].startswith("The receiver sits at a desk with papers")
    assert shot(r["ctx"]["plan"], "B8a")["image_prompt"].startswith("The receiver already wears the watch")
    assert [c["shot_id"] for c in r["ctx"]["critic"]["changes"]] == ["B8a", "B2a"] and [c["shot_id"] for c in r["ctx"]["critic"]["open"]] == ["B6a"]
    warnings = " ".join(r["steps"]["ok_plan"]["output"]["warnings"])
    assert "Look at B6a: He may see the box too early." in warnings and "Changed by the critic, B8a" in warnings
    assert "Armband" in asked[0][1] and "words_in_total" in asked[0][1] and "send_your_item" not in asked[0][1]


def test_the_clip_start_field_does_not_block_the_approve_button():
    """A clip used twice starts at e.g. 3.08. That is not a step of 0.1, and inside the form the browser would refuse Approve without a word."""
    page = (Path(__file__).parent.parent / "app/static/index.html").read_text(encoding="utf-8")
    assert "const inp=el('input',{type:'number',form:''," in page


# ---- checks, prompts of clips, prices ----
def test_a_check_that_was_not_answered_is_not_a_pass():
    bad, again = {k: q[1] for k, q in qc.QUESTIONS.items()}, {k for k, q in qc.QUESTIONS.items() if q[2]}
    some = {k: bad[k] for k in ("hands_ok", "same_scene")}
    assert qc._verdict({"hands_ok": True, "same_scene": True}, some, again, "fine")["badges"] == [["ok", "fine"]]
    out = qc._verdict({"hands_ok": True}, some, again, "fine")
    assert out["badges"] == [["warn", "Not checked: same scene"]] and not out["retry"]
    out = qc._verdict({"hands_ok": "false", "same_scene": False, "problems": "He wears a coat."}, some, again, "fine")
    assert not out["retry"] and out["badges"][0] == ["warn", "Clothes or light changed since the shot before: He wears a coat."]  # shown, but no new try
    assert qc._verdict({"hands_ok": False, "same_scene": True}, some, again, "fine")["retry"]


def test_a_talking_person_and_the_hook_picture():
    s = shot(example(), "B1a")
    text = realism.story_motion(s, ["Slower."])
    assert realism.TALKS in text and "No sound." in text and "strap" not in text and text.endswith("Also: Slower.")
    assert realism.TALKS not in realism.story_motion(shot(example(), "B7a"))
    assert realism.CALM in prompt_of(example(), "B1a", hook=True) and "middle of a sentence" in prompt_of(example(), "B1a")
    assert realism.CALM not in prompt_of(example("maker_process"), "B1a", hook=True)  # nobody is in that picture


def test_estimates(client):
    t = flows.Tools(flows.bots.ALL[E], flows.bots.ALL[E].bot("ugc_story"), 0)
    for name in TEMPLATES:
        still, lean, full = (recipe.estimate(t, m, name) for m in ("stills_only", "lean", "full"))
        assert 0.2 < still < lean <= full, name
        assert recipe.estimate(t, "video", name) > still
    assert abs(recipe.estimate(t, "stills_only") - SPEC["cost_modes"]["stills_only"]["estimate"]) < 0.1  # the number in style.yaml is still right
    label = client.get(f"/api/ws/{E}/models").json()["slots"]["lean"]["label"]
    assert "UGC story" in label and "lean" in label


# ---- hook, captions, end card, sounds ----
HOOK = [{"text": "Du suchst ein", "weight": "small"}, {"text": "Geschenk", "weight": "big"}, {"text": "für ihn", "weight": "italic"}]


def test_the_hook_follows_the_voice_or_builds_up_fast():
    timed = editor.word_times("Du suchst ein Geschenk für ihn? Ich auch.", 1.0, 4.0)
    words, covered = editor.hook_times(HOOK, timed)
    assert covered == 6 and [w["start"] for w in words] == [t for t, *_ in timed[:6]]
    words, covered = editor.hook_times([{"text": "Ganz anderer Text", "weight": "big"}], timed)
    assert covered == 0 and words[0]["start"] == 1.0 and words[-1]["start"] < 2.2
    late = editor.word_times("So sieht eine Geldbörse aus, die es genau einmal gibt.", 0.1, 4.0)
    assert editor.hook_times([{"text": "genau einmal", "weight": "big"}], late)[1] == 0  # said too late to wait for it


def test_captions_one_word_at_a_time():
    style = {**SPEC["captions"], "label": "Szene nachgestellt"}
    voices = [(0.1, 4.0, "Du suchst ein Geschenk für ihn? Ich auch.", .52, "kinetic_hook"),
              (5.0, 3.0, "Donaudampfschifffahrtsgesellschaft – mit Gravur, klar.", .68, "single_word"), (9.0, 1.0, "Nichts davon.", .5, "none")]
    items = editor.caption_items(voices, "Du suchst ein Geschenk für ihn", style, (1080, 1920), 400, HOOK)
    hook, words = [i for i in items if i["track"] == "hook"], [i for i in items if i["track"] == "captions"]
    assert [i["text"] for i in hook] == ["Du", "suchst", "ein", "Geschenk", "für", "ihn"] and len({i["start"] + i["frames"] for i in hook}) == 1
    assert hook[3]["style"]["size"] > hook[4]["style"]["size"] > hook[0]["style"]["size"] and hook[4]["style"]["font"] == "Montserrat Medium Italic"
    assert [i["text"] for i in words] == ["Ich", "auch", "Donaudampfschifffahrtsgesellschaft", "mit", "Gravur", "klar"]
    assert all(a["start"] + a["frames"] <= b["start"] for a, b in zip(words, words[1:])) and words[0]["start"] >= hook[0]["start"] + hook[0]["frames"]
    assert words[2]["style"]["size"] < words[3]["style"]["size"] and words[2]["y"] == int(.68 * 1920)  # a long word gets smaller
    many = [{"text": "Geschenkverpackungsidee", "weight": "big"}] * 5
    block = timeline.stacked_hook([{**w, "start": 0} for w in many], 30, size=78, width=830, height=650)
    assert max(i["y"] for i in block) - min(i["y"] for i in block) < 650 and all(i["x"] < 90 + 830 for i in block)
    old = editor.caption_items([(0.1, 2.0, "Eins zwei drei.")], "Hook", style, (1080, 1920), 100)  # story_gift: as before
    assert [i["id"] for i in old][:3] == ["label", "hook", "cap-1-1-1"] and old[2]["spans"]


def test_end_card_types_and_opens_in_the_editor(tmp_path, jpg):
    (tmp_path / "p.jpg").write_bytes(jpg)
    card = {"seconds": 2.5, "dissolve_frames": 3, "shop": "Stilvan", "line": "Dein Text. Dein Armband.", "question": "stilvan.de", "small": "Klein", "snow": True}
    endcard.background(tmp_path / "p.jpg", card, 2.5, tmp_path / "end.mp4")
    assert abs(media.probe(tmp_path / "end.mp4")[0] - 2.5) < .05
    tts.stub("Du suchst ein Geschenk für ihn? Ich auch.", tmp_path / "v.wav")
    tts.stub("Klick", tmp_path / "box_lid.wav")
    tl = editor.compose([editor.Segment("still", tmp_path / "p.jpg", 4)], [editor.Voice(.1, tmp_path / "v.wav", "Du suchst ein Geschenk für ihn? Ich auch.", .52,
                        "kinetic_hook")], tmp_path, hook="x", captions={**SPEC["captions"], "label": "L"}, card={**card, "clip": "end.mp4"}, audio=SPEC["audio"],
                        hook_words=HOOK, effects=[{"file": tmp_path / "box_lid.wav", "start": 1.0, "seconds": .5, "db": -26}])
    items = {i["id"]: i for i in tl["items"]}
    assert timeline.problems(tl) == [] and items["end"]["kind"] == "clip" and items["sfx-1"]["track"] == "sfx" and items["sfx-1"]["start"] == 30
    total = tl["canvas"]["frames"]
    for key in ("end-shop", "end-question"):  # everything is typed well before the end
        i = items[key]
        assert i["animation"]["preset"] == "typewriter" and i["start"] + 2 * len(i["text"]) < total - 15 and i["start"] + i["frames"] == total
    assert max(i["y"] for i in items.values() if i["track"] == "end") < .8 * 1920  # above TikTok's own texts
    project, files = freecut.write(tl, tmp_path, tmp_path / "videos" / "1", "engraving-1", "Test")
    back, notes = freecut.read(project, files, tl, project, tmp_path)
    assert notes == [] and {i["id"] for i in back["items"]} == set(items) and timeline.problems(back) == []


def test_sound_effects_from_your_folder(tmp_path):
    for name in ("box_lid.mp3", "box_lid-2.wav", "box_lidless.mp3", "laser_hum.wav", "paper.txt"):
        (tmp_path / name).write_bytes(b"x")
    p = example("maker_process")
    shot(p, "B1a")["sfx"], shot(p, "B4a")["sfx"] = "box_lid", "paper"
    starts, at = {}, 0
    for _, s in rules.shots(p):
        starts[s["id"]], at = (at, 2.0), at + 2.0
    tool = type("T", (), {"run_id": 1, "data_dir": lambda self, name: tmp_path})()
    ctx = {"plan": p}
    out = recipe.effects(ctx, tool, starts)
    assert [(e["name"], e["file"].name, e["start"], e["seconds"]) for e in out] == [("box_lid", "box_lid.mp3", 0, 2.0), ("laser_hum", "laser_hum.wav", 4.0, 4.0)]
    assert ctx["no_sound"] == ["paper"]
