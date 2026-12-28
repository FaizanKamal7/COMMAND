"""brand_ad: the page "Video maker", the plan and its prompts for every kind of product, a free test ad and the paid path with stand-ins."""
import copy
import io

import httpx
import pytest
from PIL import Image

from app import config, editor, flows, media, timeline, vision
from tests.test_app import E, H, client, decide, post, store  # noqa: F401
from tests.test_story_gift import act, settle, waiting
from tests.test_ugc_story import PRODUCTS, approve_until
from tests.test_video import jpg  # noqa: F401
from workspaces.engraving import catalog, qc
from workspaces.engraving.bots import STYLES
from workspaces.engraving.styles.brand_ad import recipe

SPEC = STYLES["brand_ad"].spec
SHOTS = SPEC["types"]["premium_gift"]["shots"]


def start(c, code=200, **inputs):
    r = c.post(f"/api/ws/{E}/bots/brand_ad/run", json={"inputs": {"ad_type": "premium_gift", "product_id": "stilvan_cognac_20", **inputs}}, headers=H)
    assert r.status_code == code, r.text
    return r.json()["id"]


def planned(product, **more):
    """The plan of the first step, without the app around it."""
    ctx = {"ad_type": "premium_gift", "direction": "she_gives", "place": "cafe", "side": "catalog", "product": product, "cast": catalog.DEMO_CASTS[0], "shots": {}, **more}
    known = recipe.words(ctx)
    ctx["plan"] = {"title": "T", "engraving": dict(SPEC["engraving"]), "slogan": "Persönlich graviert.", "music_mood": "elegant", "caption": "Für dich.",
                   "shots": {s["id"]: {"text": s["text"], "scene": recipe.sentence(s["scene"], known), "motion": recipe.sentence(s["motion"], known)} for s in SHOTS}}
    return ctx


def test_you_choose_the_type_of_ad_then_the_product(client):
    bots = {b["id"]: b for b in client.get(f"/api/ws/{E}").json()["bots"]}
    brand, ugc = bots["brand_ad"]["ad_types"], bots["ugc_story"]["ad_types"]
    assert [x["id"] for x in brand] == ["premium_gift"] and [x["id"] for x in ugc] == ["gift_story", "everyday_carry", "maker_process"]
    assert brand[0]["set"] == {"ad_type": "premium_gift"} and 0.5 < brand[0]["cost"] < 3
    assert {"stilvan_cognac_20", "stilvan_wallet_cognac"} <= {x[0] for x in brand[0]["products"]}  # not only watches
    for b in ("brand_ad", "ugc_story"):
        keys = {i["key"]: i for i in bots[b]["inputs"]}
        assert keys["product_id"]["options"] and all(set(x["ask"]) | set(x["set"]) <= set(keys) for x in bots[b]["ad_types"])
    assert bots["manager"]["ad_types"] == []


def test_a_ugc_story_keeps_the_product_you_chose(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    for _ in range(2):
        rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "video", "product_id": "stilvan_wallet_cognac"}})["id"]
        r = settle(client, rid)
        assert waiting(r) == "ok_variant" and r["ctx"]["variant"]["product_id"] == "stilvan_wallet_cognac"
    rid = post(client, f"ws/{E}/bots/ugc_story/run", {"inputs": {"template": "gift_story", "cost_mode": "video", "product_id": "gone"}})["id"]
    assert settle(client, rid)["status"] == "blocked"


@pytest.mark.parametrize("name", sorted(PRODUCTS))
def test_every_kind_of_product_gets_complete_prompts(name):
    product = PRODUCTS[name]
    if product["category"] not in SPEC["types"]["premium_gift"]["categories"]:
        return
    for way in SPEC["directions"]:
        for side in SPEC["sides"]:
            ctx = planned(product, direction=way, side=side)
            assert recipe.problems(ctx, ctx["plan"])[0] == []
            for s in SHOTS:
                prompt = recipe.picture_prompt(ctx, s, [], [])
                assert "{" not in prompt + ctx["plan"]["shots"][s["id"]]["motion"] and " a a " not in prompt
                assert ('"ALEX ♥ EMMA" / "14 · 02 · 2024"' in prompt) == recipe.engraved(ctx, s)
                assert catalog.CATEGORIES[product["category"]]["english"] in prompt or not s.get("product")
    if product["category"] != "strap":
        assert "watch" not in " ".join(x["scene"] + x["motion"] for x in ctx["plan"]["shots"].values())


def test_who_gives_and_where_the_engraving_is():
    strap = PRODUCTS["stilvan_cognac_20"]
    she, he = planned(strap), planned(strap, direction="he_gives", side="outside")
    assert she["plan"]["shots"]["S1"]["scene"].startswith("The man sits") and "He looks down" in she["plan"]["shots"]["S1"]["scene"]
    assert he["plan"]["shots"]["S1"]["scene"].startswith("The woman sits") and "The man slides" in he["plan"]["shots"]["S2"]["motion"]
    hero = SHOTS[-1]
    assert "outer, visible side" in (p := recipe.picture_prompt(he, hero, [], [])) and "never on the outside" not in p and "inner, skin-facing" not in p
    assert "never on the outside" in recipe.picture_prompt(she, hero, [], [])
    assert "worn black silicone strap" in she["plan"]["shots"]["S1"]["scene"] and "nobody speaks" in recipe.motion({**she, "shots": {"S4": {}}}, Quiet(), SHOTS[3])


class Quiet:
    def lessons(self, role=None):
        return {}


def test_the_plan_is_checked(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    rid = start(client, line1="Für Papa")
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and r["ctx"]["plan"]["engraving"] == {"line1": "Für Papa", "line2": ""}
    for wrong in ({"S5.text": "Nur 24,90 €"}, {"S1.scene": 'A man at a table with a sign "Rolex".'}, {"engraving.line1": "x" * 40}, {"S1.text": "Wort " * 20},
                  {"engraving.line1": ""}, {"caption": "Das beste Armband"}):
        fields = {f["key"]: f["value"] for f in r["steps"]["ok_plan"]["output"]["fields"]}
        decide(client, rid, **{**fields, **wrong}, code=409)
    assert settle(client, start(client, product_id="gone"))["status"] == "blocked"


def test_a_free_test_ad(client, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(httpx, "AsyncClient", None)  # nobody is called
    build = editor.build
    monkeypatch.setattr(editor, "build", lambda *a, **k: build(*a, **{**k, "preview": True}))
    rid = start(client)
    r = settle(client, rid)
    decide(client, rid, **{"S2.text": "Von ihr. Für ihn."})
    r = approve_until(client, rid, settle(client, rid), "ok_video")
    tl = timeline.load(store().files / "videos" / str(rid))
    ids = {i["id"]: i for i in tl["items"]}
    assert timeline.problems(tl) == [] and len([i for i in ids if i.startswith("shot-")]) == 5 and "label" not in ids
    assert ids["line-S2"]["text"] == "Von ihr. Für ihn." and "line-S4" not in ids and ids["end-question"]["text"] == "stilvan.de"
    assert len([i for i in ids if i.startswith("room-")]) == 5  # the clips keep their own sound: the click, the box
    low, high = SPEC["total_seconds"]
    assert r["steps"]["ok_video"]["output"]["can_edit"] and low <= media.probe(store().files / r["ctx"]["video"])[0] <= high and store().run_cost(rid) == 0
    decide(client, rid)
    assert settle(client, rid)["status"] == "done" and store().videos("brand_ad")[0]["angle"] == "she_gives"


def test_the_paid_path_with_stand_ins(client, monkeypatch, jpg):
    buf, seen, now = io.BytesIO(), {"pictures": [], "clips": []}, {}
    Image.new("RGB", (64, 112), "brown").save(buf, "JPEG")

    async def image(prompt, photos):
        seen["pictures"].append((prompt, len(photos)))
        return buf.getvalue()

    async def video(picture, prompt, seconds, resolution, model, *, audio=False, job=None, note=None):
        seen["clips"].append((prompt, seconds, audio))
        editor._run(["-f", "lavfi", "-i", f"testsrc=s=360x640:d={seconds}:r=24", "-c:v", "libx264", "-preset", "ultrafast", str(store().files / "stand-in.mp4")])
        return (store().files / "stand-in.mp4").read_bytes(), 0.2

    async def look(prompt, images):
        if prompt.startswith("Read the text"):
            return {"text": "Alex Emma / 14.02.2024", "readable": True}, 0.001, 1, 1
        wrong = {"hands_ok": False} if now["sid"] == "S4" and "frames of one video clip" in prompt and len(seen["clips"]) == 4 else {}
        return {**{k: True for k in [*qc.QUESTIONS, *qc.CLIP] if f'"{k}"' in prompt}, "problems": "", **wrong}, 0.001, 1, 1
    ask = qc._ask

    async def named(t, sid, prompt, images):
        now["sid"] = sid
        return await ask(t, sid, prompt, images)
    for where, name, new in ((media, "create_image", image), (media, "create_video", video), (vision, "ask", look), (qc, "_ask", named), (httpx, "AsyncClient", None),
                             (config, "GEMINI_API_KEY", "g"), (config, "text_model", lambda: ""), (config, "VIDEO_MONTHLY_BUDGET_USD", 20.0)):
        monkeypatch.setattr(where, name, new)
    for kind in ("outer", "inner", "buckle"):
        client.post(f"/api/ws/{E}/catalog/products/stilvan_cognac_20/photos?kind={kind}", content=jpg, headers=H)
    cast = {**copy.deepcopy(catalog.DEMO_CASTS[0]), "status": "approved"}
    for person in cast["people"]:
        person.update(front=f"{person['key']}-front.jpg", half="", front_ok=True, half_ok=True)
        (store().files / person["front"]).write_bytes(buf.getvalue())
    store().save_cast(cast)

    rid = start(client)
    r = settle(client, rid)
    assert waiting(r) == "ok_plan" and seen["pictures"] == [] and "costs about $" in r["steps"]["ok_plan"]["output"]["context"], r["steps"]
    decide(client, rid)
    r = settle(client, rid)
    assert waiting(r) == "ok_pictures", r["steps"]
    # references: his face; both faces and S1; three product photos and S2; two and S1, S3; three and S4
    assert [n for _, n in seen["pictures"]] == [1, 3, 4, 4, 4]
    assert any(b[1] == "Engraving reads correctly" for b in r["ctx"]["shots"]["S3"]["badges"])
    act(client, rid, "S5", "regenerate", prompt="Product hero macro on the wrist, soft light on the leather.")
    assert seen["pictures"][-1][0].startswith("Product hero macro on the wrist")
    r = act(client, rid, "S5", "regenerate", prompt='A sign with "Text" on it, very large.')
    assert "no text in quotes" in r["ctx"]["problems"]["S5"] and len(seen["pictures"]) == 6  # refused, nothing paid
    r = approve_until(client, rid, settle(client, rid), "ok_clips")
    assert len(seen["clips"]) == 6 and all(audio for *_, audio in seen["clips"]) and "avoid it: hands or fingers warp" in seen["clips"][4][0]  # S4 was made again
    assert abs(store().run_cost(rid) - (6 * config.CALL_PRICES["image"] + 6 * 0.2)) < 0.05
    kept = {}
    monkeypatch.setattr(editor, "build", lambda segs, voices, *a, **k: (kept.update(segs=segs, **k), (_ for _ in ()).throw(ValueError("stop")))[1])
    for s in SHOTS:
        act(client, rid, s["id"], "approve", approved=True, what="clip")
    decide(client, rid)
    settle(client, rid)
    assert [s.mute for s in kept["segs"]] == [False] * 5 and len(kept["texts"]) == 3


def test_too_little_money_stops_before_the_pictures(client):
    class Poor:
        def video_budget_left(self):
            return 0.05
    old, config.live_media = config.live_media, lambda: True
    try:
        with pytest.raises(flows.Blocked, match="cheaper video model"):
            recipe.guard(Poor(), "the pictures", 0.2)
    finally:
        config.live_media = old
