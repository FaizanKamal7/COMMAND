"""Text the code adds to every picture and motion prompt. The idea model never writes these, so they cannot be
forgotten or watered down. Everything here is English, because the picture and video models follow English best."""
from pathlib import Path

from . import catalog

PRODUCT_LOCK = ("Use the exact watch strap from the product reference images: same leather color and texture, same stitching "
                "color, same buckle shape and finish, same width. Do not redesign or restyle it.")

STRAP_RULES = (
    "The strap is attached to the watch at both lugs. The buckle piece and the long holed piece are on opposite sides of the "
    "watch case. The tail goes through the keeper loop. "
    "The strap follows the natural curve of the wrist and sits flat against the skin. No twisting, no floating, no extra straps, "
    "no duplicated buckles. "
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
