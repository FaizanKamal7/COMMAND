"""The real straps (products.yaml) and the cast library (the same people in every scene).

products.yaml lives on the data volume, data/files/engraving/catalog/products.yaml, so it survives updates of the
code; the Catalog page edits it. Product photos are in catalog/<product id>/. Casts are in the database."""
import re
import shutil
from pathlib import Path

import yaml

EXAMPLE = Path(__file__).parent / "products.example.yaml"
ID = re.compile(r"^[a-z0-9_]{2,40}$")
PHOTO_KINDS = ("outer", "inner", "buckle", "worn")
TEXT_FIELDS = ("name", "fit", "colour", "leather", "buckle", "stitching", "inner_side")
FLAGS = ("fits_most_watches", "apple_watch")

# Who is in a cast. The giver tells the story; the receiver wears the watch and reacts.
CAST_KINDS = {
    "couple": {"label": "Couple", "people": {"giver": "She (gives the gift, tells the story)", "receiver": "He (gets the strap)"}},
    "dad": {"label": "Dad and grown-up child", "people": {"giver": "Daughter or son (gives the gift)", "receiver": "Dad (gets the strap)"}},
    "friends": {"label": "Friends", "people": {"giver": "Friend who gives the gift", "receiver": "Friend who gets the strap"}},
}


# ---- products ----
def folder(store) -> Path:
    path = store.files / "catalog"
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup(store) -> None:
    """At every start: a workspace without a catalog gets the example file."""
    path = folder(store) / "products.yaml"
    if not path.exists():
        shutil.copy(EXAMPLE, path)


def products(base: Path) -> list[dict]:
    path = base / "products.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [normal(p) for p in data if isinstance(p, dict) and p.get("id")]


def normal(p: dict) -> dict:
    out = {"id": str(p["id"]), "example": bool(p.get("example")), **{k: str(p.get(k) or "").strip() for k in TEXT_FIELDS},
           **{k: bool(p.get(k)) for k in FLAGS}, "engraving_max_chars": int(p.get("engraving_max_chars") or 28),
           "engraving_lines": int(p.get("engraving_lines") or 2), "photos": []}
    for i, ph in enumerate(p.get("photos") or []):
        if isinstance(ph, dict) and ph.get("file"):
            out["photos"].append({"file": str(ph["file"]), "kind": ph.get("kind") if ph.get("kind") in PHOTO_KINDS else "outer",
                                  "rank": int(ph.get("rank") or i + 1)})
    out["photos"].sort(key=lambda x: x["rank"])
    return out


def problems(p: dict) -> list[str]:
    out = []
    if not ID.match(p["id"]):
        out.append("The id may only use a-z, 0-9 and _, 2 to 40 characters.")
    out += [f"Fill in: {k.replace('_', ' ')}." for k in TEXT_FIELDS if not p[k]]
    if p["apple_watch"] and p["fits_most_watches"]:
        out.append("An Apple Watch strap does not fit almost any watch. Switch off one of the two.")
    if not 1 <= p["engraving_lines"] <= 3 or not 5 <= p["engraving_max_chars"] <= 60:
        out.append("Engraving: 1 to 3 lines, 5 to 60 characters per line.")
    return out


def save_products(base: Path, items: list[dict]) -> None:
    text = ("# Stilvan product catalog. Edited on the Catalog page. Photos are in catalog/<id>/.\n"
            + yaml.safe_dump([normal(p) for p in items], allow_unicode=True, sort_keys=False, width=120))
    tmp = base / "products.yaml.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(base / "products.yaml")


def product(base: Path, product_id: str) -> dict | None:
    return next((p for p in products(base) if p["id"] == product_id), None)


def photo_paths(base: Path, p: dict, limit: int | None = None) -> list[Path]:
    """The product's reference photos that exist, best first."""
    paths = [base / p["id"] / ph["file"] for ph in p["photos"]]
    return [x for x in paths if x.is_file()][:limit]


def usable(base: Path, live: bool = False) -> list[dict]:
    """Products a video may show: those with at least two photos, so the picture model copies the real strap.
    In dry run, products without photos count too if there is nothing else, so it works on a fresh install."""
    items = products(base)
    with_photos = [p for p in items if len(photo_paths(base, p)) >= 2]
    return with_photos if live else (with_photos or items)


def describe(p: dict) -> str:
    """The product facts in English, for image prompts and for the idea model."""
    fit = "an Apple Watch (rectangular smartwatch case, no logo visible)" if p["apple_watch"] else f"watches with {p['fit']} lugs"
    return (f"{p['colour']} {p['leather']} watch strap for {fit}, {p['stitching']} stitching, {p['buckle']}; "
            f"inner side: {p['inner_side']}")


# ---- casts ----
# Used only in dry run while no real cast is approved: descriptions, no pictures.
DEMO_CASTS = [
    {"id": "cast_couple_30s_01", "label": "Demo couple, early 30s", "kind": "couple", "status": "demo", "people": [
        {"key": "giver", "description": "a woman in her early 30s with shoulder-length dark blonde hair, light freckles and a "
                                         "mustard-yellow knit sweater", "front": "", "half": ""},
        {"key": "receiver", "description": "a man in his early 30s with short brown hair, a trimmed beard and a navy-blue "
                                            "crew-neck sweatshirt", "front": "", "half": ""}]},
    {"id": "cast_dad_son_01", "label": "Demo dad and son", "kind": "dad", "status": "demo", "people": [
        {"key": "giver", "description": "a man in his late 20s with short black hair, glasses and a grey hoodie", "front": "", "half": ""},
        {"key": "receiver", "description": "a man around 60 with grey hair, a grey moustache and a checked flannel shirt",
         "front": "", "half": ""}]},
    {"id": "cast_friends_01", "label": "Demo friends", "kind": "friends", "status": "demo", "people": [
        {"key": "giver", "description": "a woman in her late 20s with curly black hair in a bun and a rust-orange jacket",
         "front": "", "half": ""},
        {"key": "receiver", "description": "a man in his late 20s with a buzz cut, light stubble and an olive-green overshirt",
         "front": "", "half": ""}]},
]


def cast_problems(c: dict) -> list[str]:
    out = []
    if not ID.match(c.get("id", "")):
        out.append("The cast id may only use a-z, 0-9 and _, for example cast_couple_30s_01.")
    if c.get("kind") not in CAST_KINDS:
        out.append("Choose couple, dad or friends.")
    for person in c.get("people", []):
        if len(person.get("description", "").split()) < 6:
            out.append(f"Describe {person['key']} in at least 6 words: age, hair, face, clothing.")
    return out


def new_cast(cast_id: str, label: str, kind: str, descriptions: dict[str, str]) -> dict:
    return {"id": cast_id, "label": label, "kind": kind, "status": "draft",
            "people": [{"key": key, "role": role, "description": descriptions.get(key, "").strip(),
                        "front": "", "half": "", "front_ok": False, "half_ok": False}
                       for key, role in CAST_KINDS.get(kind, CAST_KINDS["couple"])["people"].items()]}


def cast_ready(c: dict) -> bool:
    return all(p["front"] and p["half"] and p["front_ok"] and p["half_ok"] for p in c["people"])


def person(c: dict, key: str) -> dict | None:
    return next((p for p in c["people"] if p["key"] == key), None)


def portrait_prompt(p: dict, shot: str) -> str:
    """English prompt for one cast reference picture. shot: front or half."""
    if shot == "front":
        return (f"Photorealistic front-facing portrait photo of {p['description']}. Head and shoulders, looking straight into the "
                "camera with a relaxed, friendly expression, plain light grey background, soft window light from one side, natural "
                "skin texture with pores, no retouching, shallow depth of field, vertical 9:16. No text, no logos, no watch.")
    return (f"Photorealistic half-body photo of the same person as in the reference portrait: {p['description']}. Standing in a "
            "cosy, warm living room, relaxed pose, both arms and hands visible, wearing the outfit described. Soft window light "
            "from one side, natural skin texture, real phone photo look, vertical 9:16. No text, no logos, no watch.")
