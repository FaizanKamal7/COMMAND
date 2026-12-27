"""Hard rules for a story script, checked in code. errors stop approval; warnings are shown to the owner.

Checked here: lengths and word counts, no prices / discounts / delivery promises, no exclamation marks in the voiceover,
no product superlatives, no customer claims or ratings, no third-party brands (Apple only as "passend für Apple Watch"),
"für fast jede Uhr" only for products that fit almost any watch, the engraving in the S5 prompt, no quoted text in any
other picture prompt, the chosen variant, and nothing reused from the last 30 ideas."""
import re
import unicodedata

WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")
PRICE = re.compile(r"(\d+([.,]\d+)?\s*(€|euro|eur\b))|(€\s*\d)|\b\d+\s*%|\b(rabatt|gutschein|sale|angebot|reduziert|gratis|"
                   r"kostenlos\w*|versandkostenfrei|lieferung|liefer\w*|versand\w*|morgen da|in \d+ tagen)\b", re.I)
SUPERLATIVE = re.compile(r"\b(best\w*|perfekt\w*|hochwertigst\w*|einzigartig\w*|unvergleichlich\w*|weltbest\w*|"
                         r"premium\w*)\s+(armband|armbänder|uhrenarmband|leder|qualität|produkt|verarbeitung)\b|nummer\s*(1|eins)|"
                         r"\btestsieger\b", re.I)
SUPERLATIVE_OTHER = re.compile(r"\b(best\w*|perfekt\w*|hochwertigst\w*|einzigartig\w*|unvergleichlich\w*|premium\w*)\s+"
                               r"(geldbörse|geldbeutel|portemonnaie|brieftasche|schlüsselanhänger|anhänger|halsband|becher|tumbler|"
                               r"edelstahl\w*)\b", re.I)
CLAIMS = re.compile(r"\b(kunden|kundin|kundinnen|bewertung\w*|rezension\w*|sterne\w*|testimonial|tausende|"
                    r"alle lieben)\b|★|⭐", re.I)
BRANDS = ["rolex", "omega", "casio", "seiko", "swatch", "fossil", "tissot", "garmin", "samsung", "fitbit", "cartier", "tag heuer",
          "breitling", "longines", "hublot", "citizen", "daniel wellington", "gucci", "nike", "adidas", "hermès", "hermes"]
SEXUAL = re.compile(r"\b(sex\w*|nackt\w*|porno\w*|erotik\w*|orgasm\w*|bett\s*geschichten)\b", re.I)
QUOTED = re.compile(r"[\"“„«]([^\"”“«»]{2,})[\"”“»]")


def words(text: str) -> list[str]:
    return WORD.findall(text or "")


def norm(text: str) -> str:
    """For comparing texts: lower case, no punctuation, single spaces, umlauts kept."""
    text = unicodedata.normalize("NFC", text or "").casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def engraving_text(idea: dict) -> str:
    e = idea.get("engraving") or {}
    return " / ".join(x for x in (e.get("line1", ""), e.get("line2", "")) if x.strip())


def viewer_texts(idea: dict) -> dict[str, str]:
    """Everything a viewer hears or reads, by where it is."""
    out = {"hook_text": idea.get("hook_text", ""), "caption": idea.get("caption", "")}
    for s in idea.get("scenes", []):
        out[f"{s.get('id')} voiceover"] = s.get("vo", "")
    return out


def text_problems(texts: dict[str, str], product: dict | None) -> tuple[list[str], list[str]]:
    """What viewers may see and hear, for every style. texts: where it is -> German text. Returns (errors, warnings)."""
    errors, warnings, strap = [], [], not product or product.get("category", "strap") == "strap"
    apple = bool(product and product.get("apple_watch"))
    for where, text in texts.items():
        low_text = text.lower()
        if PRICE.search(text):
            errors.append(f"{where}: no prices, discounts or delivery promises.")
        if "voiceover" in where and "!" in text:
            errors.append(f"{where}: no exclamation marks.")
        if SUPERLATIVE.search(text) or (not strap and SUPERLATIVE_OTHER.search(text)):
            errors.append(f"{where}: no superlatives about the product.")
        if CLAIMS.search(text):
            errors.append(f"{where}: no customers, reviews, ratings or stars.")
        if SEXUAL.search(text):
            errors.append(f"{where}: cheeky is fine, sexual is not.")
        for brand in BRANDS:
            if re.search(rf"\b{re.escape(brand)}\b", low_text):
                errors.append(f'{where}: no third-party brand names ("{brand}").')
        if "apple" in low_text:
            ok = apple and all(m.start() >= 12 and low_text[m.start() - 12:m.start()] == "passend für "
                               for m in re.finditer(r"apple", low_text))
            if not ok:
                errors.append(f'{where}: Apple only as "passend für Apple Watch", and only for Apple Watch straps.')
        if re.search(r"fast jede[rn]? uhr", low_text) and not (product and product.get("fits_most_watches")):
            errors.append(f'{where}: "für fast jede Uhr" is not true for this product.')
        if strap and re.search(r"\b(strap|uhrband|band)\b", low_text) and "armband" not in low_text:
            warnings.append(f'{where}: call the strap "Armband".')
    return errors, warnings


def check(idea: dict, spec: dict, product: dict | None, variant: dict, recent: list[dict]) -> tuple[list[str], list[str], dict]:
    """Returns (errors, warnings, too_long) where too_long maps a scene id to the estimated and allowed seconds."""
    errors, warnings, too_long = [], [], {}
    voice = spec["voice"]
    scenes = {s.get("id"): s for s in idea.get("scenes", [])}

    # the variant the owner chose wins
    for key in ("angle", "hook_type", "engraving_tone", "occasion", "cast_id", "product_id"):
        if idea.get(key) != variant.get(key):
            errors.append(f'{key} must be "{variant.get(key)}" (the chosen experiment), not "{idea.get(key)}".')

    # lengths
    if len(words(idea.get("title", ""))) > 6:
        errors.append("The title has more than 6 words.")
    if len(words(idea.get("hook_text", ""))) > 7:
        errors.append(f'The hook text has {len(words(idea["hook_text"]))} words; at most 7.')
    total = 0
    for sid, s in scenes.items():
        n = len(words(s.get("vo", "")))
        total += n
        if n > voice["words_per_scene"]:
            errors.append(f"{sid} voiceover has {n} words; at most {voice['words_per_scene']}.")
        scene_spec = next((x for x in spec["scenes"] if x["id"] == sid), None)
        if scene_spec:
            seconds = estimate_seconds(s.get("vo", ""), voice["chars_per_second"])
            if seconds + voice["pad_seconds"] > scene_spec["max"]:
                too_long[sid] = (round(seconds, 1), scene_spec["max"] - voice["pad_seconds"])
    low, high = voice["words_total"]
    if not low <= total <= high:
        errors.append(f"The voiceover has {total} words in total; it must have {low} to {high}.")
    for sid, (est, allowed) in too_long.items():
        warnings.append(f"{sid} voiceover takes about {est} s to say; the scene allows {allowed:.1f} s. Shorten it, or the scene runs longer.")

    # engraving
    e = idea.get("engraving") or {}
    limit = product["engraving_max_chars"] if product else 28
    for key in ("line1", "line2"):
        if len(e.get(key, "")) > limit:
            errors.append(f"Engraving {key} has {len(e[key])} characters; at most {limit}.")
    s5 = scenes.get("S5", {})
    for line in (e.get("line1", ""), e.get("line2", "")):
        if line.strip() and f'"{line.strip()}"' not in s5.get("image_prompt", ""):
            errors.append(f'The S5 picture prompt must contain the engraving line in quotes: "{line.strip()}".')
    if e.get("line1") and norm(engraving_text(idea)).replace(" ", "") not in norm(s5.get("vo", "")).replace(" ", ""):
        warnings.append("The S5 voiceover should read the engraving out word for word.")
    for sid, s in scenes.items():
        if sid != "S5" and QUOTED.search(s.get("image_prompt", "")):
            errors.append(f"{sid} picture prompt contains quoted text. Only S5 may show text.")
        if sid != "S5" and re.search(r"\b(logo|brand name|sign that reads|text that reads|caption)\b", s.get("image_prompt", ""), re.I):
            warnings.append(f"{sid} picture prompt mentions text or a logo. Only S5 may show text.")
        if s.get("type") == "clip" and not (s.get("motion") or "").strip():
            errors.append(f"{sid} is a clip and needs a motion text.")

    # what viewers see and hear
    more = text_problems(viewer_texts(idea), product)
    errors += more[0]
    warnings += more[1]
    for sid, s in scenes.items():
        for brand in [*BRANDS, "apple"]:
            if re.search(rf"\b{re.escape(brand)}\b", s.get("image_prompt", "").lower()):
                errors.append(f"{sid} picture prompt names a brand ({brand}); no logos may be visible.")

    # nothing reused from the last ideas
    seen_eng = {norm(engraving_text(r)) for r in recent}
    seen_hook = {norm(r.get("hook_text", "")) for r in recent} | {norm(next((s.get("vo", "") for s in r.get("scenes", [])
                                                                              if s.get("id") == "S1"), "")) for r in recent}
    seen_title = {norm(r.get("title", "")) for r in recent}
    if norm(engraving_text(idea)) in seen_eng:
        errors.append("This engraving was used in one of the last 30 ideas.")
    if norm(idea.get("hook_text", "")) in seen_hook or norm(scenes.get("S1", {}).get("vo", "")) in seen_hook - {""}:
        errors.append("This hook was used in one of the last 30 ideas.")
    if norm(idea.get("title", "")) in seen_title:
        errors.append("This story title was used in one of the last 30 ideas.")
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings)), too_long


def estimate_seconds(text: str, chars_per_second: float) -> float:
    return len((text or "").strip()) / chars_per_second
