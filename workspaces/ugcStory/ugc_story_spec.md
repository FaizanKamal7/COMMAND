# Spec: `ugc_story` — story ads with real-looking characters, for every Stilvan product

Put this file and `reference_storyboard.jpg` in `docs/specs/` of `engraving-ops`.

**The goal:** a style that makes short story ads (20–35 s, 9:16, German) for any engravable product. The ads have recurring characters who stay consistent, actions that make physical sense, and none of the typical AI mistakes. The reference ad is **inspiration for the structure only**. We don't copy its product, wording or visuals.

Products this has to cover:
- **About 90 %: our own products:** leather watch straps, leather goods (wallets, key fobs, pet collars), tumblers and other engravable items in the catalog.
- **Later: "Send us your item":** the customer sends their own item (their wallet, watch, tumbler) and we engrave it.
- **Later: business customers:** team gifts or branded items (company logo on straps, tumblers, leather goods).

---

## 1. What the reference ad does well (copy these ideas, not the ad)

A 30 s German UGC ad for engraved wooden watches. 15 shots. See `reference_storyboard.jpg`.

| What | How it does it | Why it works |
|---|---|---|
| Hook | narrator selfie, talks to camera for 6.8 s: a question ("Du suchst noch ein Geschenk für deinen Partner, aber hast einfach keine Idee?") + a promise ("Ich zeig mal, was mir richtig gut angekommen ist.") | a real-looking person with a real problem in the first 2 s |
| Story | search → discovery → reveal → detail → variety → gift wrap → reaction → wearing it → hug → end card | one person's story, so it doesn't feel like an ad |
| Pacing | long hook, then shots of 1–2 s, montage at 1 s per shot | stops the scroll, then keeps energy |
| Text | first question as stacked words in mixed sizes (bold key words), then ONE word at a time, centred | readable without sound |
| Voice | one first-person narrator, ≈ 70 words in 28 s (2.5 words/s) | — |
| End card | product hero, logo types on, slogan, search bar types the URL, snow | clear next step |

**Its mistakes (which we must avoid):** the narrator's clothes change between scenes with no reason; a second, unexplained couple appears for one shot; product details drift between shots.

## 2. Story templates (the plan picks one; add more later as data, not code)

Each template is a list of beats. Every beat has a job; the plan fills in the product, people and words.

| Template | For | Beats |
|---|---|---|
| `gift_story` | partner, dad, friend; any product | hook (giver talks to camera) → problem (no idea / old worn item) → discovery → product detail → engraving reveal → gift moment → reaction → payoff (using it) → end card |
| `everyday_carry` | buying for yourself: wallet, strap, tumbler | hook (POV or bold statement) → morning routine → the product in use (3 short moments) → close-up of the personal engraving → end card |
| `send_your_item` (later) | customer's own item | hook ("Die alte Geldbörse von meinem Opa…") → the old item and why it matters → packing it / sending it → engraving process (real footage) → getting it back → emotional payoff → end card |
| `team_gift` (later, B2B) | companies | hook (office manager: "Was schenkt man 20 Kollegen?") → problem (boring gifts) → samples with the logo → engraving process (real footage) → handing out at the office → colleagues using them → end card with "Für Firmen: Anfrage an …" |
| `maker_process` | trust + skill | hook (the finished piece) → rewind: blank item → laser engraving close-up (real footage) → finishing → result in use → end card |

The beat list, min/max seconds, who appears and the caption mode are in `style.yaml` per template. The plan model may skip a beat marked `optional`.

## 3. Real footage first, AI only where it is safe

This is the most important rule against AI garbage. **Every shot has a `source`:**

| `source` | Use for | Why |
|---|---|---|
| `real_photo` | the product itself, the engraving, close-ups | AI changes stitching, buckles, logos and text. Our real photos don't |
| `real_clip` | the laser engraving, hands working with the product, unboxing of the real box | AI lasers, sparks and smoke look fake. We will have our own xTool, so we can film this ourselves |
| `ai_still` | people, rooms, gift moments, reactions, with the product only small or not in focus | safe with reference photos and a Ken Burns move |
| `ai_clip` | people moving: smiling, looking up, turning, a slow push-in | only simple motions (rules in §4) |

- New folder `data/files/engraving/footage/` with a small index (`footage.yaml`: id, file, product_id, what it shows, seconds, orientation). The plan model gets this list and must use a real clip or photo where one fits, before asking for AI.
- If a needed real shot is missing, the plan lists it under `missing_footage` ("15 s close-up: laser engraving a name on the cognac strap, top view") so I can film it. The video can still be made with an AI still in its place, marked with a warning badge.
- For engraving close-ups, the engraving text in an AI picture must match exactly (`qc.engraving_matches`). If it doesn't after one retry, use the real photo or a still with the text added by code.

## 4. Realism rules (the "physics critic")

### 4.1 What AI clips are allowed to show
Allowed (one action per clip, 3–5 s, slow):
- a person smiles, laughs, looks up, looks at their wrist, turns their head, nods
- slowly lifting a lid that is already unlocked; slowly lifting a tumbler; holding a wallet still
- camera: slow push-in, slow pan, gentle handheld sway

Not allowed in AI clips (cut around it instead, so it happens between two shots):
- putting a strap on a watch or a watch on a wrist; buckling; threading a strap through lugs; fastening a collar on a pet
- handing an object from one person to another (show "gives" → cut → "already holding it")
- pouring a drink; liquids; steam; fire; the laser
- unwrapping paper, tying ribbons, writing, typing on a keyboard in close-up
- reading readable text, phone screens with text, mirrors and reflections, crowds, more than 2 people in frame
- fast motion, spinning objects, a hand touching a face

### 4.2 Physics checklist (applied to every shot in the plan)
- **Scale:** each product has real dimensions in the catalog (`size_mm`, e.g. strap 20 mm wide, tumbler 9 × 26 cm, wallet 11 × 9 cm). Prompts state the size relative to the hand ("the wallet fits in one palm").
- **Contact and gravity:** objects rest on a surface or are held with a described grip ("held between thumb and two fingers"). Nothing floats.
- **Object states carry over:** the plan tracks each prop's state through the shots: box `closed → open`, gift `unwrapped → wrapped`, tumbler `empty`, strap `on watch / loose`. A shot may only change a state if the action is shown or happens across a cut.
- **Which side:** the watch is always on the same wrist (left by default); a person always holds a cup with the same hand in one scene.
- **Light and time:** each location has one light direction and time of day. Shots in the same location keep them.
- **Clothes:** each person has one fixed look per location. A look may only change when the location (or day) changes.
- **Hands:** max two hands in a close-up, fingers relaxed, no hands overlapping each other.

### 4.3 The critic step
After the plan is written and before any picture is paid for, a second AI call reviews the plan with §4.1–4.2 and returns `{shot_id, problem, fix}` for every risky shot. Fixes are applied automatically when simple ("he puts on the watch" → "he already wears the watch and glances at it, smiling"), otherwise shown on the approval board.

### 4.4 Picture and clip checks (extend `qc.py`)
- Pictures (existing `qc.check` + new questions): correct number of fingers; product matches the reference photos (colour, buckle, stitching, logo); size plausible next to hands; same face as the cast photos; same clothes and light as the previous shot in this location; no extra text.
- Clips (new): take 3 frames (start, middle, end) and ask the vision model whether the product changes shape or colour, a face changes, hands or fingers warp, or anything appears or disappears. One automatic retry, then show it to me with the reason.
- Cheap first: picture checks run before any clip is made from that picture.

## 5. Consistency "bible" (one per video, written by the plan step)

- `cast`: role → `cast_id` (from the approved cast library) + `looks` per location (wardrobe words).
- `locations`: id → English description + light + time of day. One reference picture per location is generated once (no people) and passed as a reference to every shot there.
- `props`: id → description + list of states.
- `world`: season, colour grade, lens ("35 mm phone camera, natural light, slight grain, realistic skin").
- `realism.image_prompt` appends the matching parts of the bible to every prompt. The plan model never writes these locks itself, so they can't be forgotten (same idea as today).
- Clips that continue an action in the same location get the **last frame of the previous clip** as an extra reference.

## 6. Catalog changes (`products.yaml`)

Add to each product (keep the existing fields):
```yaml
category: strap | wallet | key_fob | pet_collar | tumbler | other
size_mm: [length, width, height]
engrave_surface: "inner side of the strap, near the buckle hole"
engrave_look: "burned-in, dark brown on light tan leather"   # tumbler: "powder coat removed, bright steel shows"
handling: "held flat between two fingers; lies flat on a table"  # how it is held and rests, for prompts
custom_allowed: true      # may the ad say "dein eigener Text"
```
Voiceover rules per category (in the prompt): straps keep the existing rules ("Armband", "für fast jede Uhr" only if true, Apple Watch wording). B2B and "send your item" are only used when `config` enables them.

## 7. Pipeline (steps with approval boards, like `story_gift`)

1. **Pick** template + product + cast + occasion (existing `experiments.pick`, extended with `template`).
2. **Plan** (one AI call, JSON below): the bible, every beat with its VO line, shots with `source`, prompts, motion, prop states, caption marks, sound cues, and `missing_footage`.
3. **Critic** (§4.3), then approval and edits.
4. **Location references** (cheap, once).
5. **Voice** for all lines first. Real line lengths set shot lengths (existing `timeline` / `shorten`).
6. **Pictures** for `ai_still` / `ai_clip` shots, with references: product photos + cast photos for that look + location reference. QC (§4.4).
7. **Clips** for `ai_clip` shots (cost mode + budget guard). Clip QC.
8. **Edit** with `editor.build`: real clips and photos are just more `Segment`s. Preview, then final.

## 8. Plan format (sketch for `schema.json`)

```json
{
  "template": "gift_story | everyday_carry | send_your_item | team_gift | maker_process",
  "title": "string",
  "occasion": "none|valentinstag|geburtstag|jahrestag|vatertag|muttertag|weihnachten",
  "product_id": "string",
  "engraving": {"line1": "≤ product max", "line2": "string"},
  "bible": {
    "world": {"season": "", "grade": "", "camera": ""},
    "cast": [{"role": "narrator", "cast_id": "", "looks": {"kitchen_morning": "cream knit sweater, hair in a low bun"}}],
    "locations": [{"id": "kitchen_morning", "prompt": "English, no people", "light": "window light from the left", "time": "morning"}],
    "props": [{"id": "gift_box", "description": "small matte black box", "states": ["closed", "open", "wrapped"]}]
  },
  "hook_words": [{"text": "Geschenk", "weight": "big|italic|small"}],
  "beats": [
    {
      "id": "B1", "role": "hook", "vo": "German", "caption_mode": "kinetic_hook|single_word|none", "caption_y": 0.52,
      "shots": [
        {
          "id": "B1a",
          "source": "real_photo|real_clip|ai_still|ai_clip",
          "footage_id": "only for real_*",
          "location": "kitchen_morning",
          "people": [{"role": "narrator", "look": "kitchen_morning"}],
          "props": [{"id": "gift_box", "state": "closed"}],
          "product_visible": "none|small|hero",
          "image_prompt": "English",
          "motion": "English, one simple action (ai_clip only)",
          "zoom": "in|out|pan_left|pan_right",
          "talking": false,
          "weight": 1.0,
          "sfx": "none|box_lid|paper|laser_hum"
        }
      ]
    }
  ],
  "missing_footage": [{"what": "English", "seconds": 4, "for_shot": "B5a"}],
  "end_card": {"slogan": "German", "show_search_bar": true, "snow": false},
  "music_mood": "string",
  "caption": "TikTok caption"
}
```

Checks in `problems()` (the existing pattern): VO word count fits the length (≈ 2.5 words/s); each beat's VO fits its max seconds; every person and look exists in the bible; looks only change with the location; prop states only change across a shown action or a cut; `ai_clip` motions contain no forbidden action from §4.1 (keyword list + critic); readable text only in `real_photo` shots or in engraving stills that pass `engraving_matches`; no invented customers, reviews, ratings or prices; "Szene nachgestellt" label on.

## 9. Text, end card, sound (unchanged ideas from the reference)

- **Captions:** `kinetic_hook` for the first sentence (words build up in stacked rows, 2–3 key words big and bold, 1–2 italic, the rest small; left of centre, 45–60 % height, never over the face), then `single_word` (one word at a time, white bold with a thin shadow, centred about 52 % height, lower when the product is in the middle). Implement as ASS events in `editor.subtitles`, optional per style.
- **End card** (2–2.5 s): hero shot of the real product, the shop name typing on, slogan, optional search bar typing `stilvan.de`, optional snow for Christmas.
- **Sound:** music bed about −24 dB under the voice with ducking, up to about −12 dB on the end card; optional sound effects from a local folder; loudnorm −14 LUFS like today.

## 10. Three example plans (short)

**A. `gift_story`, strap, partner, funny:** narrator selfie in her kitchen, "Du suchst noch ein Geschenk für ihn, aber hast keine Idee?" → he is at his desk, old cracked strap on his left wrist (ai_still) → her hands open our black box (real_clip) → strap detail (real_photo) → engraving close-up (real_photo, VO reads it) → she gives the box, cut (ai_still) → he reads the inside and laughs (ai_clip: only laughing) → he already wears it, glances at it, grins (ai_still) → end card.

**B. `everyday_carry`, tumbler:** POV hook "Mein Lieblingsbecher hat meinen Namen drauf" → morning: tumbler on the car's cup holder (ai_still, no liquid) → desk: she lifts it slowly (ai_clip) → gym bag (ai_still) → close-up of the engraved name (real_photo) → end card.

**C. `team_gift` (later), tumblers with a logo:** office manager to camera "Was schenkt man 20 Kollegen, die schon alles haben?" → samples with the logo on a meeting table (real_photo) → laser engraving close-up (real_clip) → box of 20 tumblers in the office (ai_still) → two colleagues smiling at their desks, tumblers on the desk (ai_still) → end card "Für Firmen: Anfrage über stilvan.de".

## 11. Acceptance test

1. Dry run (stub voice, placeholder pictures, any real footage in the folder) makes a 25–35 s preview for each active template.
2. The schema plus `problems()` reject: a look change inside one location, a forbidden action in an `ai_clip`, a prop state that jumps without a cut.
3. The critic step returns fixes for a plan that contains "he buckles the strap on" or "she pours coffee into the tumbler".
4. The plan lists `missing_footage` when no real engraving clip exists.
5. Cost estimate per cost mode is shown before any paid call; the budget guard stops over-budget runs.
6. `story_gift` and `single_take` still work unchanged.
