"""ugc_story, phases 1-3: products, templates, the plan and its rules, the critic, your own footage, the bible, and a free test
video per template."""
import base64
import copy
import io
import json
import random
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app import ai, config, editor, media, timeline
from tests.test_app import E, H, client, decide, post, store  # noqa: F401
from tests.test_story_gift import act, settle, waiting
from tests.test_video import jpg  # noqa: F401
from workspaces.engraving import catalog, compliance, critic, experiments, footage, realism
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
    """Approve the places and the shots."""
    r = settle(c, rid)
    for step in ("ok_places", "ok_shots"):
        assert waiting(r) == step, r["steps"]
        board = r["steps"][step]["output"]["board"]
        if any(not b["approved"] and "approve" in b["actions"] for b in board):
            decide(c, rid, code=409)
        for b in board:
            if "approve" in b["actions"]:
                act(c, rid, b["id"], "approve", approved=True)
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
    assert waiting(r) == "ok_video", r["steps"]
    clips = [i for i in timeline.load(store().files / "videos" / str(rid))["items"] if i["kind"] == "clip"]
    assert len(clips) == 2 and clips[0]["in"] == 45 and store().video_spent() == 0


def test_a_paid_maker_video_waits_for_real_laser_footage(client, monkeypatch, tmp_path):
    monkeypatch.setitem(SPEC, "dry_run_only", False)
    monkeypatch.setattr(config, "text_model", lambda: "test-model")
    start = lambda: settle(client, post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "maker_process", "cost_mode": "lean"}})["id"])  # noqa: E731
    assert "needs a real clip of the laser" in start()["steps"]["pick"]["output"]["Stopped"]
    add_shot(client, clip_bytes(tmp_path, 3), kind="laser", shows="laser, top view", product_id="stilvan_wallet_cognac")
    r = start()
    assert waiting(r) == "ok_variant" and r["ctx"]["variant"]["product_id"] == "stilvan_wallet_cognac"
    decide(client, r["id"], product_id="stilvan_cognac_20", angle="maker", engraving_tone="warm", occasion="none", code=409)


def test_what_the_picture_model_gets(client, monkeypatch, jpg):
    """The paid path of phase 3 with Google replaced: one empty picture per place, then every shot with its references in order."""
    calls, buf = [], io.BytesIO()
    Image.new("RGB", (64, 112), "brown").save(buf, "JPEG")

    async def image(prompt, photos):
        calls.append((prompt, len(photos)))
        return buf.getvalue()
    monkeypatch.setattr(media, "create_image", image)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(config, "text_model", lambda: "")
    monkeypatch.setattr(config, "VIDEO_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setitem(SPEC, "dry_run_only", False)
    for kind in ("outer", "buckle"):
        client.post(f"/api/ws/{E}/catalog/products/stilvan_cognac_20/photos?kind={kind}", content=jpg, headers=H)
    cast = {**copy.deepcopy(catalog.DEMO_CASTS[0]), "status": "approved"}
    for person in cast["people"]:
        person.update(front=f"{person['key']}-front.jpg", half="", front_ok=True, half_ok=True)
        (store().files / person["front"]).write_bytes(buf.getvalue())
    store().save_cast(cast)
    monkeypatch.setitem(SPEC["templates"]["maker_process"], "needs_footage", False)
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "lean"}})["id"]
    settle(client, rid)
    decide(client, rid, angle="partner_funny", engraving_tone="funny", occasion="none", product_id="stilvan_cognac_20")
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and calls == [], r["steps"]
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_places" and len(calls) == 4 and all(n == 0 and realism.EMPTY_ROOM in text for text, n in calls)
    for b in r["steps"]["ok_places"]["output"]["board"]:
        act(client, rid, b["id"], "approve", approved=True)
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_shots" and len(calls) == 4 + 9
    made = r["ctx"]["shots"]
    assert made["B4a"]["real"].startswith("photo:")
    assert made["B2b"]["refs"] == ["the face and hair of the receiver", "the place", "the shot before this one in the same place"]
    assert made["B7a"]["refs"] == ["the product", "the product", "the face and hair of the receiver", "the place", "the shot before this one in the same place"]
    assert all(n == len(made[s]["refs"]) for s, (_, n) in zip([k for k, x in made.items() if "refs" in x], calls[4:]))
    assert abs(store().run_cost(rid) - 13 * config.CALL_PRICES["image"]) < 1e-9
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
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(httpx, "AsyncClient", None)
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "lean"}})["id"]
    r = settle(client, rid)
    assert "still being built" in r["steps"]["brief"]["output"]["Stopped"] and store().run_cost(rid) == 0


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
