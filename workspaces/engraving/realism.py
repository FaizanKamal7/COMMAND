"""Text the code adds to every picture and motion prompt. The idea model never writes these, so they cannot be
forgotten or watered down. Everything here is English, because the picture and video models follow English best."""
import re
from pathlib import Path

from . import catalog

PRODUCT_LOCK = ("Use the exact watch strap from the product reference images: same leather color and texture, same stitching "
                "color, same buckle shape and finish, same width. Do not redesign or restyle it.")

STRAP_FIT = (
    "The strap is attached to the watch at both lugs. The buckle piece and the long holed piece are on opposite sides of the "
    "watch case. The tail goes through the keeper loop. "
    "The strap follows the natural curve of the wrist and sits flat against the skin. No twisting, no floating, no extra straps, "
    "no duplicated buckles. ")
STRAP_RULES = STRAP_FIT + (
    "The engraving is on the inner, skin-facing side of the long piece. It is never on the outside, never mirrored, never upside "
    "down relative to the camera.")
WATCH_RULE = ("The watch case is a realistic size for the wrist: 38-44 mm on an adult wrist. No visible brand logos, no readable "
              "text on the dial or case back.")
OLD_STRAP_FIT = "The old strap is attached at both lugs and follows the natural curve of the wrist."
HANDS = "Hands: five fingers, natural grip, realistic nails and skin, fingers not merging with the strap."
PHOTO = ("Real photography look: natural skin texture, realistic light from one main source, shallow depth of field, vertical "
         "9:16, no text overlays, no watermarks.")
NO_TEXT = "No readable text, letters, numbers, logos or brand names anywhere in the picture."
OLD_STRAP = ("The watch in this picture wears an old, worn, cracked strap that is NOT the product from the reference images. "
             "Do not show the product strap.")
ADULTS = "Adults only."

MOTION_RULES = (
    "One continuous, slow, natural movement and one simple camera move (slow push-in, small handheld drift or gentle pan). "
    "No cuts, no zoom bursts. "
    "Objects keep their exact shape, size and position: the strap does not bend unnaturally, stretch, change color or change "
    "shape, and the watch does not change. "
    "Faces and bodies stay the same as in the first frame. "
    "No speech, no voices, no singing, no on-screen text. Only quiet room sound (fabric rustle, soft room tone). No music, "
    "traffic, birds or other voices. "
    "The engraving is never shown in a clip.")


def image_prompt(scene: dict, spec: dict, idea: dict, cast: dict | None, product: dict | None,
                 lessons: list[str] | None = None) -> str:
    """The idea model's prompt plus: who the people are, the product lock, realism and text rules, and lessons."""
    parts = [scene["image_prompt"].strip()]
    for key in spec.get("people", []):
        person = catalog.person(cast, key) if cast else None
        if person:
            name = "the gift-giver" if key == "giver" else "the receiver"
            what = "only the hands of " + name if spec.get("hands_only") else name
            parts.append(f"{what[0].upper()}{what[1:]} is {person['description']}. Use this person's reference image(s).")
    if spec.get("product") and product:
        parts.append(f"The strap: {catalog.describe(product)}.")
        parts.append(PRODUCT_LOCK)
    if spec.get("old_strap"):
        parts.append(OLD_STRAP)
    if spec.get("product"):
        parts.append(STRAP_RULES)
    elif spec.get("watch"):
        parts.append(OLD_STRAP_FIT)
    if spec.get("product") or spec.get("watch"):
        parts.append(WATCH_RULE)
    if spec.get("people") or spec.get("product"):
        parts.append(HANDS)
    if spec.get("text"):
        lines = [x for x in (idea["engraving"]["line1"], idea["engraving"]["line2"]) if x.strip()]
        parts.append("The ONLY text in the picture is the engraving, exactly: " + " / ".join(f'"{x}"' for x in lines)
                     + ". Spell it exactly like this, letter by letter. Nothing else is written anywhere.")
    else:
        parts.append(NO_TEXT)
    parts += [PHOTO, ADULTS]
    if lessons:
        parts.append("Also follow: " + " ".join(lessons))
    return " ".join(parts)


def motion_prompt(scene: dict, lessons: list[str] | None = None) -> str:
    text = f"{(scene.get('motion') or '').strip()} {MOTION_RULES}"
    return text + (" Also: " + " ".join(lessons) if lessons else "")


def references(spec: dict, cast: dict | None, product: dict | None, catalog_dir: Path, limit: int) -> list[Path]:
    """Reference pictures for one scene, within the model's limit. Strap photos first, then the people in the scene
    (half-body, then front portrait). If that is too many: the best two strap photos and each person's half-body shot."""
    strap = catalog.photo_paths(catalog_dir, product) if spec.get("product") and product else []
    people = [catalog.person(cast, k) for k in spec.get("people", [])] if cast else []
    files = Path(catalog_dir).parent  # cast pictures are in the workspace files folder
    halves = [files / p["half"] for p in people if p and p.get("half")]
    fronts = [files / p["front"] for p in people if p and p.get("front")]
    refs = [*strap, *halves, *fronts]
    if len(refs) > limit:
        refs = [*strap[:2], *halves]
    return [r for r in refs if r.is_file()][:limit]


# ---- ugc_story: the bible of a plan, appended to every picture prompt ----
# The plan model writes the bible once; this code adds the matching parts to each shot, so clothes, rooms, objects and light
# cannot drift. story_gift does not use anything below.
HAND_MM = 190  # an adult hand, from the wrist to the fingertip
LOCK = ("Use the exact {thing} from the product reference images: same colour, material, shape, proportions, seams and finish. "
        "Do not redesign or restyle it.")
STORY_HANDS = "Hands: five fingers each, at most two hands, relaxed natural grip, realistic nails and skin, fingers not merging with any object."
GRAVITY = "Real gravity and contact: every object rests on a surface or is held with a visible grip. Nothing floats."
EMPTY_ROOM = "An empty place: no people, no hands, no products, no gift boxes."
NAMES = {"giver": "the gift-giver", "receiver": "the receiver"}


# The clothes in a cast description belong to its half-body photo. Here the plan's look decides.
CLOTHES = re.compile(r"(,| and| with| in)\s+(a|an|his|her)\s+((?!\b(and|with)\b)[^,])*\b(sweater|sweatshirt|pullover|jumper|hoodie|t-shirt|shirt|overshirt|"
                     r"blouse|cardigan|jacket|coat|blazer|dress|vest|top)\b", re.I)


def _look(plan: dict, person: dict) -> str:
    cast = next((c for c in plan["bible"]["cast"] if c["role"] == person["role"]), None)
    return cast["looks"].get(person["look"], "") if cast else ""


def _world(plan: dict) -> str:
    w = plan["bible"]["world"]
    return f"Season: {w['season']}. Colours: {w['grade']}. Camera: {w['camera']}."


def place(plan: dict, location: str) -> dict:
    return next(x for x in plan["bible"]["locations"] if x["id"] == location)


def scale(product: dict) -> str:
    """The product's real size, also next to a hand."""
    if not product["size_mm"]:
        return ""
    longest = max(product["size_mm"])
    return (f"Real size: {' x '.join(f'{x:g}' for x in product['size_mm'])} mm, so its longest side is about {longest / HAND_MM:.1f} times "
            "the length of an adult hand.")


def location_prompt(plan: dict, location: str) -> str:
    """The reference picture of a place: made once, then passed to every shot there."""
    x = place(plan, location)
    return f"{x['prompt'].strip().rstrip('.')}. Light: {x['light']}. Time of day: {x['time']}. {_world(plan)} {EMPTY_ROOM} {NO_TEXT} {PHOTO}"


STORY_MOTION = ("One continuous, slow, natural movement and one simple camera move (slow push-in, small handheld drift or gentle pan). No cuts, "
                "no zoom bursts. Objects keep their exact shape, size, colour and position; nothing appears, disappears or changes into "
                "something else. Faces, hair, clothes and hands stay the same as in the first frame. No readable text. No sound.")
TALKS = ("The person talks to the camera the whole time with small, natural mouth movements, relaxed, with short pauses and a blink, like a "
         "phone message to a friend. No exaggerated lips, no gestures in front of the face.")
CALM = ("Framing: the face is in the upper third of the picture and fully visible. The left and middle part below the face is calm, because "
        "words are laid over it later.")


def speech_motion(shot: dict, line: str, lessons: list[str] | None = None) -> str:
    """The motion prompt of a clip in which the person really says the line: the lips fit, because the clip makes its own voice."""
    said = " ".join(line.replace('"', "").split())
    return " ".join([(shot.get("motion") or "").strip(), TALKS,
                     f'After a short breath the person says in German, word for word and nothing else: "{said}" The voice is warm, natural and '
                     "relaxed, native German, like telling a friend. The lips match every word. After the last word the person is silent and keeps "
                     "looking at the camera. Only this one voice and very quiet room tone: no music, no other sounds.",
                     STORY_MOTION.replace("No readable text. No sound.", "No subtitles, no readable text."), *(["Also: " + " ".join(lessons)] if lessons else [])])


def camera_motion(engraving: bool = False) -> str:
    """For a real photo or the engraving: only the camera moves, so nothing about the product can change."""
    text = "The engraved text stays exactly as in the first frame, letter by letter, sharp and still." if engraving else "No new text appears."
    return ("Nothing in the picture moves. Only the camera moves: one slow, steady push-in with a slight parallax, soft light on the material. No cuts, "
            f"no zoom bursts, no hands, no people. The object keeps its exact shape, size, colour and position. {text} No sound.")


def story_motion(shot: dict, lessons: list[str] | None = None) -> str:
    """The motion prompt of an AI clip without sound. Used for a talking person only if the clip cannot carry the whole line."""
    return " ".join([(shot.get("motion") or "").strip(), *([TALKS] if shot.get("talking") else []), STORY_MOTION, *(["Also: " + " ".join(lessons)] if lessons else [])])


def story_references(shot: dict, cast: dict | None, product: dict, catalog_dir: Path, limit: int, room: Path | None = None,
                     before: Path | None = None) -> list[tuple[str, Path]]:
    """(what it is, file) for one shot, most important first when there is not enough room: two product photos, the faces, the
    place, the shot before in this place, then more product photos. Only front portraits: the half-body photos show other clothes."""
    files = Path(catalog_dir).parent
    photos = catalog.photo_paths(catalog_dir, product) if shot["product_visible"] != "none" else []
    people = [(NAMES[p["role"]], catalog.person(cast, p["role"])) for p in shot["people"]] if cast else []
    refs = [("the product", p) for p in photos[:2]]
    refs += [(f"the face and hair of {name}", files / person["front"]) for name, person in people if person and person.get("front")]
    refs += [("the place", room)] if room else []
    refs += [("the shot before this one in the same place", before)] if before else []
    refs += [("the product", p) for p in photos[2:]] if shot["product_visible"] == "hero" else []
    return [(what, path) for what, path in refs if path.is_file()][:limit]


def story_prompt(shot: dict, plan: dict, cast: dict | None, product: dict, refs: list[tuple[str, Path]], *, engraving: bool = False,
                 hook: bool = False, fix: str = "", lessons: list[str] | None = None) -> str:
    """The picture prompt of one shot: what the plan wrote, then the people and clothes, place, objects, product and rules.
    engraving: this shot shows the readable engraving. hook: words are laid over it. fix: what was wrong with the last try."""
    x, thing = place(plan, shot["location"]), catalog.CATEGORIES[product["category"]]["english"]
    parts = [shot["image_prompt"].strip()]
    if refs:
        parts.append("Reference images, in this order: " + "; ".join(f"{n}. {what}" for n, (what, _) in enumerate(refs, 1)) + ".")
    for p in shot["people"]:
        person, name = catalog.person(cast, p["role"]) if cast else None, NAMES[p["role"]]
        if person:
            parts.append(f"{name[0].upper()}{name[1:]} is {CLOTHES.sub('', person['description'])}.")
        parts.append(f"In this picture {name} wears exactly this: {_look(plan, p)}. Ignore the clothes in the reference images of this person's face.")
    parts.append(f"Place: {x['prompt'].strip().rstrip('.')}. Light: {x['light']}. Time of day: {x['time']}.")
    if any(what == "the place" for what, _ in refs):
        parts.append("It is the same place as in the reference image, with the same furniture, walls and light.")
    if any(what.startswith("the shot before") for what, _ in refs):
        parts.append("Same people, clothes, objects and light as in the shot before; only the action and the framing are new.")
    props = {p["id"]: p["description"] for p in plan["bible"]["props"]}
    parts += [f"{props[p['id']].strip().rstrip('.').capitalize()}: {p['state'].replace('_', ' ')}." for p in shot["props"]]
    worn = product["category"] in (catalog.STRAP, "pet_collar") and re.search(r"\bwear\w*\b", shot["image_prompt"], re.I)
    if shot["product_visible"] != "none":
        parts.append(f"The product: {catalog.describe(product)}.")
        parts.append(LOCK.format(thing=thing))
        parts += [s for s in (scale(product), f"How it is held and rests: {product['handling']}." if product["handling"] and not worn else "") if s]
        if shot["product_visible"] == "small":
            parts.append("The product is small in the picture and not the sharpest point.")
    wrist = product["category"] == catalog.STRAP and shot["people"]
    if wrist or re.search(r"\bwatch\b", shot["image_prompt"], re.I):
        parts.append(WATCH_RULE)
    if wrist:
        parts.append("A watch on a wrist is always on the left wrist.")
        if shot["product_visible"] != "none" and worn:
            parts.append(STRAP_RULES)
        elif shot["product_visible"] == "none" and re.search(r"\bold\b.*\bstrap\b", shot["image_prompt"], re.I):
            parts += [OLD_STRAP, OLD_STRAP_FIT]
    parts.append(GRAVITY)
    if shot["people"] or shot["product_visible"] != "none":
        parts.append(STORY_HANDS)
    if engraving:
        lines = [x for x in (plan["engraving"]["line1"], plan["engraving"]["line2"]) if x.strip()]
        parts.append(f"The engraving is on the {product['engrave_surface']}: {product['engrave_look']}. The ONLY text in the picture is the "
                     "engraving, exactly: " + " / ".join(f'"{x}"' for x in lines) + ". Spell it exactly like this, letter by letter. Nothing else "
                     "is written anywhere.")
    else:
        if shot["product_visible"] != "none":
            parts.append("The engraved side is turned away from the camera.")
        parts.append(NO_TEXT)
    if hook and shot["people"]:
        parts.append(CALM)
    if shot.get("talking"):
        parts.append("The mouth is slightly open, as if in the middle of a sentence.")
    parts += [_world(plan), PHOTO, ADULTS]
    if fix:
        parts.append(f"The last try had this mistake, avoid it: {fix}")
    if lessons:
        parts.append("Also follow: " + " ".join(lessons))
    return " ".join(parts)
