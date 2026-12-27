"""Your own real shots for the videos: data/files/engraving/footage/ with the index footage.yaml.

Each entry: id, file, kind, product_id (empty: fits every product), shows (what you see, English), engraving (the exact text
that is readable in it, "line 1 / line 2"), seconds and orientation. Add files on the Catalog page: videos become MP4 files the
editor can read, photos lose hidden data such as the place."""
import re
import secrets
from pathlib import Path

import yaml

from app import editor, media

KINDS = {"laser": "Laser engraving", "hands": "Hands working on the product", "unboxing": "Unboxing the real box",
         "engraving": "Finished engraving, close up", "product": "The product itself", "other": "Something else"}
LONGEST = 60  # seconds that are kept of a video
SPLIT = re.compile(r"\s*/\s*")


def items(base: Path) -> list[dict]:
    """Every shot whose file exists."""
    path = base / "footage.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else []
    out = []
    for x in data if isinstance(data, list) else []:
        if not isinstance(x, dict) or not x.get("id") or Path(str(x.get("file"))).name != x.get("file") or not (base / x["file"]).is_file():
            continue
        out.append({"id": str(x["id"]), "file": x["file"], "source": "real_clip" if x["file"].endswith(".mp4") else "real_photo",
                    "kind": x.get("kind") if x.get("kind") in KINDS else "other", "product_id": str(x.get("product_id") or ""),
                    "shows": str(x.get("shows") or ""), "engraving": str(x.get("engraving") or ""),
                    "seconds": float(x.get("seconds") or 0), "orientation": str(x.get("orientation") or "")})
    return out


def _save(base: Path, rows: list[dict]) -> None:
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / "footage.yaml.tmp"
    tmp.write_text("# Your own shots for the videos. Edited on the Catalog page.\n"
                   + yaml.safe_dump([{k: v for k, v in r.items() if k != "source"} for r in rows], allow_unicode=True, sort_keys=False, width=120),
                   encoding="utf-8")
    tmp.replace(base / "footage.yaml")


def add(base: Path, data: bytes, *, kind: str, product_id: str, shows: str, engraving: str = "") -> dict:
    """Save one video or photo. Raises ValueError if the file or the description cannot be used."""
    shows, engraving = " ".join(shows.split()), " / ".join(x for x in SPLIT.split(" ".join(engraving.split())) if x)
    if kind not in KINDS:
        raise ValueError("Choose what kind of shot this is.")
    if len(shows) < 5:
        raise ValueError("Describe in a few words what the shot shows.")
    if engraving.count("/") > 1:
        raise ValueError("Write the engraving as at most two lines: line 1 / line 2.")
    if kind == "engraving" and not engraving:
        raise ValueError("Write the exact text of the engraving, so the voice reads the same words.")
    base.mkdir(parents=True, exist_ok=True)
    fid = f"{kind}-{secrets.token_hex(4)}"
    photo, video, raw = base / f"{fid}.jpg", base / f"{fid}.mp4", base / f"{fid}.upload"
    try:
        media.clean_photo(data, photo)
        path, seconds = photo, 0.0
    except ValueError:
        photo.unlink(missing_ok=True)
        raw.write_bytes(data)
        try:
            media.probe(raw)  # says so if this is not a video either
            editor._run(["-t", str(LONGEST), "-i", str(raw), "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                         "scale='if(gt(iw,ih),-2,min(1080,iw))':'if(gt(iw,ih),min(1920,ih),-2)':flags=lanczos,fps=30,setsar=1,format=yuv420p",
                         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-map_metadata", "-1", "-movflags", "+faststart", str(video)])
            path, seconds = video, round(media.probe(video)[0], 2)
        except ValueError:
            video.unlink(missing_ok=True)
            raise ValueError("The app cannot read this file. Use a video (MP4, MOV) or a photo (JPG, PNG, WebP).") from None
        finally:
            raw.unlink(missing_ok=True)
    size = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", media.describe(path))
    row = {"id": fid, "file": path.name, "kind": kind, "product_id": product_id, "shows": shows[:300], "engraving": engraving[:130], "seconds": seconds,
           "orientation": "landscape" if size and int(size[1]) > int(size[2]) else "portrait"}
    _save(base, [*items(base), row])
    return row


def remove(base: Path, fid: str) -> None:
    rows = items(base)
    found = next((r for r in rows if r["id"] == fid), None)
    if not found:
        raise LookupError("Shot not found.")
    _save(base, [r for r in rows if r["id"] != fid])
    (base / found["file"]).unlink(missing_ok=True)


def for_product(product: dict, catalog_dir: Path) -> list[dict]:
    """The real shots a plan for this product may use: your footage, then the product's catalog photos."""
    base = catalog_dir.parent / "footage"
    own = [{**x, "path": base / x["file"]} for x in items(base) if x["product_id"] in ("", product["id"])]
    photos = [{"id": f"photo:{p['file']}", "source": "real_photo", "kind": p["kind"], "shows": f"catalog photo, {p['kind']}", "engraving": "",
               "seconds": 0.0, "orientation": "", "path": catalog_dir / product["id"] / p["file"]} for p in product["photos"]]
    return own + [p for p in photos if p["path"].is_file()]


def lines(text: str) -> tuple[str, str]:
    """An engraving text as line 1 and line 2."""
    first, *rest = SPLIT.split(text.strip()) if text.strip() else [""]
    return first, rest[0] if rest else ""
