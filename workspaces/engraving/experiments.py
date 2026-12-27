"""Which experiment comes next.

Every video stores its variant: angle, hook_type, engraving_tone, occasion, cast_id, product_id. After posting, you
enter the TikTok numbers; they become one score per video. The picker looks at each dimension on its own (there are
far too many full combinations to try each one): about 70% of the time it takes, per dimension, the value whose videos
scored best; about 30% of the time the value used least. Until there are enough scored videos it rotates evenly.
Choices always respect the compat rules in style.yaml, for example vatertag only with a dad angle."""
import random

DIMENSIONS = ("angle", "engraving_tone", "occasion", "hook_type", "cast_id", "product_id")
TEMPLATE = "template"  # styles with several story templates pick this first; story_gift has none
EXPLOIT = 0.7
MIN_SCORED = 6        # scored videos in this style before scores are used at all
MIN_PER_VALUE = 2     # scored videos a value needs before its average counts


def score(v: dict) -> float | None:
    """0-100. Half average watch time, half weighted engagement per view (capped at 100)."""
    if v.get("views") is None:
        return None
    views = max(int(v["views"]), 1)
    engagement = (v["likes"] + 2 * v["comments"] + 3 * v["shares"] + 3 * v["saves"]) / views * 100
    return round(0.5 * min(float(v["avg_watch_pct"]), 100) + 0.5 * min(engagement * 5, 100), 1)


def allowed(spec: dict, dim: str, chosen: dict, casts: list[dict], products: list[dict]) -> list[str]:
    compat, template = spec.get("compat", {}), spec.get("templates", {}).get(chosen.get(TEMPLATE), {})
    if dim == TEMPLATE:
        have = {p.get("category") for p in products}
        return [k for k in spec["variants"][TEMPLATE] if have & set(spec["templates"][k]["categories"])]
    if dim == "angle":
        kinds, angles = {c["kind"] for c in casts}, template.get("angles", spec["variants"]["angle"])
        return [a for a in angles if compat.get("angle_cast", {}).get(a) in kinds] or list(angles)
    if dim == "engraving_tone":
        return compat.get("angle_tones", {}).get(chosen.get("angle"), spec["variants"]["engraving_tone"])
    if dim == "occasion":
        limits = compat.get("occasion_angles", {})
        return [o for o in spec["variants"]["occasion"] if o not in limits or chosen.get("angle") in limits[o]]
    if dim == "cast_id":
        kind = compat.get("angle_cast", {}).get(chosen.get("angle"))
        return [c["id"] for c in casts if c["kind"] == kind] or [c["id"] for c in casts]
    if dim == "product_id":
        return [p["id"] for p in products if not template or p["category"] in template["categories"]]
    return list(spec["variants"][dim])


def pick(spec: dict, history: list[dict], casts: list[dict], products: list[dict],
         rng: random.Random | None = None) -> tuple[dict, str]:
    """Returns (variant, why). history: earlier videos of this style with their stats (newest first)."""
    rng = rng or random.Random()
    scored = [(v, s) for v in history if (s := score(v)) is not None]
    mode = "rotate" if len(scored) < MIN_SCORED else ("best" if rng.random() < EXPLOIT else "explore")
    chosen: dict = {}
    for dim in ([TEMPLATE] if TEMPLATE in spec["variants"] else []) + list(DIMENSIONS):
        options = allowed(spec, dim, chosen, casts, products)
        if not options:
            raise ValueError(f"Nothing to choose for {dim}. Add an approved cast and a product first.")
        used = {o: sum(1 for v in history if v.get(dim) == o) for o in options}
        least = min(used.values())
        fewest = [o for o in options if used[o] == least]
        value = rng.choice(fewest)
        if mode == "best":
            means = {}
            for o in options:
                points = [s for v, s in scored if v.get(dim) == o]
                if len(points) >= MIN_PER_VALUE:
                    means[o] = sum(points) / len(points)
            if means:
                top = max(means.values())
                value = rng.choice([o for o, m in means.items() if m == top])
        chosen[dim] = value
    why = {"rotate": f"Rotating evenly: only {len(scored)} of the needed {MIN_SCORED} videos have TikTok numbers yet.",
           "best": "Using what worked best so far (70% of the time).",
           "explore": "Trying what was used least (30% of the time)."}[mode]
    return chosen, why


def table(history: list[dict]) -> dict[str, list[dict]]:
    """Per dimension and value: videos made, videos scored, average score. For the Experiments page."""
    out = {}
    for dim in ([TEMPLATE] if any(v.get(TEMPLATE) for v in history) else []) + list(DIMENSIONS):
        rows: dict[str, dict] = {}
        for v in history:
            row = rows.setdefault(v.get(dim) or "-", {"value": v.get(dim) or "-", "videos": 0, "scored": 0, "total": 0.0})
            row["videos"] += 1
            if (s := score(v)) is not None:
                row["scored"] += 1
                row["total"] += s
        out[dim] = sorted(({"value": r["value"], "videos": r["videos"], "scored": r["scored"],
                            "score": round(r["total"] / r["scored"], 1) if r["scored"] else None} for r in rows.values()),
                          key=lambda r: (r["score"] is None, -(r["score"] or 0)))
    return out
