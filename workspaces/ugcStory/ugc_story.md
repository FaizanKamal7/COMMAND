# Spec: `ugc_story` style — multi-scene UGC ad pipeline (script first, consistent cast)

Give this file and `reference_storyboard.jpg` to Claude in the `engraving-ops` project.
It describes (1) a reference ad, shot by shot, and (2) what to build so the bot can make ads with the same structure for Stilvan.

> Reference: a 30 s German UGC-style ad for engraved wooden watches (brand "Holzhütte"). We copy its **structure, pacing and text style**, never its brand, wording or visuals one-to-one.

---

## 1. The reference ad in numbers

| Property | Value |
|---|---|
| Length | 29.95 s, 9:16, 30 fps |
| Shots | 15 shots, average 2.0 s. Hook shot is long (6.8 s), product montage is fast (1.0 s per shot) |
| Voiceover | one female narrator, German, first person, ~70 words in ~27.8 s (≈ 2.5 words/s) |
| People | Narrator (woman ~30), her partner (man ~35), a second older couple (≈ 50s) for one shot |
| On-screen text | (a) kinetic stacked hook text for the first question, (b) then ONE word at a time, centred |
| End card | 2.1 s: product hero shot, logo types on, slogan, fake browser search bar typing the shop URL, falling snow |
| Audio | voice is the main track; very quiet bed under it (gaps measure about −40 dB); clearly louder music/sting on the end card (about −19 dB) |

## 2. Shot list (see `reference_storyboard.jpg`)

Times in seconds. "VO" = the words spoken during the shot (read from the burned-in captions).

| # | Time | Beat | Shot (what we see) | Camera / motion | VO (German) |
|---|---|---|---|---|---|
| S1 | 0.00–6.77 | HOOK (talking head) | Narrator, selfie at arm's length, bright Christmas kitchen: cookie tray, poinsettias, window light. Burgundy cardigan, white tee | handheld selfie, slight sway, she talks to camera (lips move) | "Du suchst noch ein Geschenk für deinen Partner, aber hast einfach keine Idee? Ich zeig mal, was mir richtig gut angekommen ist." |
| S2 | 6.77–10.77 | PROBLEM / SEARCH | Over-the-shoulder: narrator (cream knit sweater) on sofa, laptop shows the product page, Christmas tree bokeh, lamp | static, hands typing | "Ich war ewig auf der Suche nach einem Geschenk, das wirklich zu ihm passt." |
| S3 | 10.77–12.30 | DISCOVERY | Hands open a wooden gift box with the logo on the lid, wooden table, fairy lights | close, lid lifts | "Dann bin ich auf [Marke] gestoßen." |
| S4 | 12.30–13.43 | REVEAL | Same box, front view, lid open, watch on burlap pillow (2–3 quick angle cuts) | cuts at 12.3 / 12.8 / 13.3 | "Handgefertigte…" |
| S5 | 13.43–15.43 | PRODUCT DETAIL | Macro of the dial in the box | slow push-in | "…Holzuhren, jede mit ihrer eigenen…" |
| S6a–c | 15.43–18.43 | VARIETY MONTAGE | 3 other models, 1.0 s each: blue/zebrawood, red/black in a dark box, skeleton dial macro | hard cuts on the beat | "Maserung. Keine gleicht der anderen." (S6c has no words) |
| S7 | 18.43–20.17 | GIFT PREP | Hands close the box, wrap it in kraft paper, tie a burgundy velvet ribbon, tea cup + pine cones | 3 cuts, top-down / close | "Seine…" |
| S8 | 20.17–21.47 | REACTION | Partner (navy henley) gets the box, mouth open in surprise; narrator from behind | medium, over her shoulder | "…Reaktion war unbezahlbar." |
| S9 | 21.47–23.27 | POV INSERT | His POV: box open in his hands, the watch | slight handheld | "…Er wollte…" |
| S10 | 23.27–25.47 | WEARING IT | Partner puts the watch on, smiles down at it | medium close | "…sie gar nicht mehr ablegen. Seitdem…" |
| S11 | 25.47–26.43 | PAYOFF | She hugs him, both smile | medium | "…trägt er sie fast jeden…" |
| S12 | 26.43–27.83 | SOCIAL PROOF | Different, older couple at a snowy window, he shows his watch, she kisses his cheek | medium | "…Tag." |
| S13 | 27.83–29.95 | END CARD | Product in box on fir branches, falling-snow overlay, logo types on letter by letter, slogan "Jetzt dein Unikat entdecken", browser search bar types the URL | static + overlays | (no caption; louder music) |

**Beat pattern to copy** (generalised):
`HOOK talking head (question + promise) → PROBLEM → DISCOVERY (brand name) → REVEAL → DETAIL → VARIETY MONTAGE → GIFT PREP → REACTION → POV → WEARING → PAYOFF → (SOCIAL PROOF) → END CARD`

## 3. Text on screen

**(a) Kinetic hook text (only the first question, 0.0–3.7 s)**
- Words appear one by one as they are spoken and **stay**, building a stacked block. The block clears at the end of the sentence (pause 3.7–4.0 s).
- Mixed type sizes and weights in one block, like this:
  - small regular: "Du suchst", "für deinen", "aber", "einfach"
  - italic, light, big: "noch ein", "hast"
  - extra bold, biggest: "Geschenk", "Partner", "keine"
  - medium: "Idee?"
- Left-of-centre, around 45–60 % of the height (over her body, never over her face). White, soft drop shadow, no box.
- Rule for the model: mark 2–3 **key words** per hook line as `big`, 1–2 as `italic`, the rest `small`.

**(b) Single-word captions (rest of the video)**
- ONE word on screen at a time, exactly when it is spoken, centred horizontally at about 52 % of the height (lower, about 80 %, when the product is in the middle of the frame).
- White, bold sans, thin shadow, no highlight colour, punctuation kept ("Geschenk,", "passt.").

## 4. Consistency rules seen (and one mistake to avoid)

- Same narrator face and hair in S1, S2, S3, S7, S8, S11 (hands only in some).
- **Mistake in the reference:** her wardrobe changes from burgundy cardigan (S1) to cream sweater (S2–S11) with no reason. In our pipeline every person gets a fixed **look per location**, and a look change is only allowed when the location changes.
- The same hero product appears in S2 (on screen), S3–S5, S9–S11 and S13. The montage shows other variants on purpose.
- One shared world: Christmas, warm tungsten light, wood and burlap textures, fairy-light bokeh in every shot.

## 5. What already exists in the project (do not rebuild)

| Need | Already in the code |
|---|---|
| Style folders with yaml / prompt / schema / recipe | `app/styles.py`, `workspaces/engraving/styles/story_gift/` |
| Script by the AI as JSON, validated, editable, approval steps | `story_gift/recipe.py` (`idea`, `ok_idea`, `check_idea`), `flows.py` |
| Same people in every scene | cast library (`t.casts()`, approved casts with reference photos), `realism.references(...)` |
| Picture per scene with references | `media.create_image(prompt, photos)` |
| Clip from a picture | `media.create_video(image, prompt, seconds, resolution)` |
| German voice per line, length drives scene length | `tts.speak`, `story_gift` `make_voice` / `timeline` / `shorten` |
| Multi-segment edit, word captions, hook text, end card, loudness | `app/editor.py` `build(...)` |
| Budget guard, cost modes | `flows.Tools._budget`, `cost_modes` in style.yaml |

## 6. What to build

### 6.1 New style folder `workspaces/engraving/styles/ugc_story/`
- `style.yaml`: the 13 beats from §2 as `scenes` (ids S1–S13, `role`, `type` still/clip per cost mode, `min`/`max` seconds, `people`, `product`, `location`, `look`). Reuse the `captions`, `end_card`, `voice`, `audio`, `cost_modes` blocks from `story_gift` and add the new keys below. Make S12 (social proof) optional (`optional: true`).
- `idea_prompt.md`: copy the rules from `story_gift/idea_prompt.md` (no invented reviews, "Armband", no prices or superlatives, English image prompts, German VO) and add the beat pattern, the 2.5 words/s budget (60–72 words for 28 s), and how to mark hook words.
- `schema.json`: the plan format in §7.
- `recipe.py`: start from `story_gift/recipe.py`; the differences are in §6.2–6.7.

### 6.2 Script first: one "director" step produces the whole plan
Order of steps (each with an approval board like today):
1. **Plan** (one AI call, JSON in §7): full VO split into lines, every shot with its picture prompt, motion, on-screen text marks, audio cues, which cast and look appear. Validate with the schema, then show it for approval and editing.
2. **World references** (new, cheap, once per video): one picture per location (`kitchen_day`, `living_room_evening`, `table_closeup`) without people. Saved and passed as a reference to every shot in that location.
3. **Voice**: all VO lines with `tts.speak` *before* any clip is paid for. Real line lengths set the shot lengths (the existing `timeline` logic). Lines that run too long go back through `shorten`.
4. **Pictures**: one per shot with references = cast photos for that look + location reference + product photos (`realism.references`).
5. **Clips** for shots with `type: clip` (respect cost mode and budget).
6. **Edit** with `editor.build`, then preview, then final.

### 6.3 Shots inside a beat
A beat can have 1–3 `shots` under ONE VO line (S4 reveal, S6 montage, S7 gift prep). The VO line's measured length is split across its shots by `weight`. In `editor.build` each shot is just another `Segment`, so the editor needs no change; the recipe makes the list.

### 6.4 Talking-head hook (S1)
The reference narrator speaks on camera. Options, pick by cost mode:
- `full`: make the S1 clip with the video model and ask it to speak the exact German line, then keep the **clip's own audio for S1** and use a matching TTS voice for the rest. Risk: voice mismatch. Test first.
- `lean` (default): clip with natural talking mouth movement, **no speech audio** (`mute: true`), TTS line on top; keep the shot short in close-up so loose lip sync is not obvious, or frame her looking down at her phone while she talks.
- `stills_only`: Ken Burns still of her smiling at the camera.
Keep the existing "Szene nachgestellt" label on screen the whole time.

### 6.5 Captions: two new modes in `editor.subtitles`
- `max_words_on_screen: 1` and `highlight` off → already almost possible; make the highlight optional.
- New `kinetic_hook`: for the hook line, the plan gives `hook_words: [{"text":"Geschenk","weight":"big"}, ...]`. Write ASS events where each word starts at its own time (from `word_times`) and ends at the end of the line, with per-word overrides: `big` → `\fs` × 1.6 + `\b1`, `italic` → `\i1` + light font, `small` → `\fs` × 0.7. Lay the words out in stacked rows (max ~14 characters per row) with `\pos` per word, left-of-centre, 45–60 % height. Needs a light/italic font next to Montserrat-ExtraBold in `static/fonts`.

### 6.6 Animated end card
Replace the still `end.png` (for this style only) with a 2–2.5 s clip:
1. hero product picture (generated as a shot, `role: end`),
2. falling snow overlay (only when `occasion: weihnachten`),
3. shop name typing on letter by letter (drawtext/ASS with per-letter start times),
4. slogan fading in,
5. optional browser search bar at the top typing `stilvan.de` (PNG bar + typed text).
Keep `end_card.line`, `question`, `small` from `story_gift`.

### 6.7 Music bed and sounds
`editor.build` has voice + clip room sound only. Add:
- `audio.music`: a licensed or self-made track file, looped/trimmed to the length, at about −24 dB under the voice with ducking (`sidechaincompress` with the voice mix as the key), rising to about −12 dB on the end card.
- optional `sfx` per shot (box lid, paper, ribbon) from a small local library folder.
Then loudnorm to −14 LUFS like now.

### 6.8 Consistency "bible" in every picture prompt
Append the same block to every prompt (in `realism.image_prompt`):
- `world`: season, light ("warm tungsten, fairy-light bokeh"), textures, colour grade, lens ("35 mm, shallow depth of field, phone-camera realism").
- `cast[look]`: face from cast photos + fixed wardrobe for that look ("cream chunky knit sweater, wavy blonde hair half up").
- `product`: product photos, "same strap colour and stitching as the reference".
And for clips in the same location, use the **last frame of the previous clip** as an extra reference when the next shot continues the action (S3 → S4, S8 → S9).

## 7. Plan format (schema sketch for `schema.json`)

```json
{
  "title": "string",
  "occasion": "none|valentinstag|geburtstag|jahrestag|vatertag|weihnachten",
  "product_id": "string",
  "cast": [
    {"role": "narrator", "cast_id": "string", "looks": {"kitchen_day": "wardrobe words", "living_room_evening": "wardrobe words"}},
    {"role": "partner", "cast_id": "string", "looks": {"living_room_evening": "wardrobe words"}}
  ],
  "world": {"season": "string", "light": "string", "palette": "string", "camera": "string"},
  "locations": [{"id": "kitchen_day", "prompt": "English, no people"}],
  "engraving": {"line1": "max 28", "line2": "max 28"},
  "hook_words": [{"text": "Du", "weight": "small"}, {"text": "Geschenk", "weight": "big"}],
  "beats": [
    {
      "id": "S1", "role": "hook",
      "vo": "German line, spoken during this beat",
      "caption_mode": "kinetic_hook | single_word | none",
      "caption_y": 0.52,
      "shots": [
        {
          "type": "clip | still",
          "location": "kitchen_day",
          "people": [{"role": "narrator", "look": "kitchen_day"}],
          "product_visible": false,
          "image_prompt": "English, max 900 chars",
          "motion": "English, for clips",
          "zoom": "in|out|pan_left|pan_right",
          "talking": true,
          "weight": 1.0,
          "sfx": "box_lid | paper | ribbon | none"
        }
      ]
    }
  ],
  "end_card": {"slogan": "German", "show_search_bar": true, "snow": true},
  "music_mood": "warm acoustic, 90 bpm",
  "caption": "TikTok caption with hashtags"
}
```

Checks in `problems()` (like `story_gift`): total VO 60–72 words; each beat's VO fits its max seconds at 15 chars/s; every person in `shots.people` exists in `cast` with that `look`; a person's look only changes when the location changes; text inside a picture only in the engraving shot; no invented reviews, ratings or prices.

## 8. Example plan for Stilvan (shortened, 13 beats)

| Beat | Shot | VO |
|---|---|---|
| S1 hook | narrator selfie, cosy kitchen, Christmas | "Du suchst noch ein Geschenk für ihn, aber hast keine Idee? Ich zeig dir, was bei ihm richtig gut ankam." |
| S2 search | over-shoulder, sofa, laptop with the Stilvan page | "Ich wollte etwas, das wirklich nur von mir ist." |
| S3 discovery | hands open a black gift box with the strap | "Dann hab ich Stilvan gefunden." |
| S4 reveal (2 shots) | strap on dark walnut, two angles | "Ein Lederarmband…" |
| S5 detail | macro of the inner side, engraving readable | "…mit einer Gravur innen, die nur er sieht." |
| S6 montage (3 shots) | 3 colours of the strap, 1 s each | "Cognac, Schwarz oder Braun." |
| S7 gift prep | hands wrap the box, ribbon | "Verpackt, und dann…" |
| S8 reaction | partner reads the inside, laughs | "…hat er die Gravur gelesen." |
| S9 POV | his view: the engraving | (VO reads the engraving word for word) |
| S10 wearing | he puts the watch on with the new strap | "Er hat es sofort angezogen." |
| S11 payoff | hug | "Und trägt es jeden Tag." |
| S12 social proof (optional) | — leave out unless real customer content exists | — |
| S13 end card | strap on fir branches, "Stilvan" types on | (music) "Dein Text. Dein Armband." |

## 9. Acceptance test
1. Dry run (stub voice, placeholder pictures) produces a 28–31 s preview with all 13 beats, the kinetic hook block in the first sentence, single-word captions after it, the end card animation and the music bed ducking under the voice.
2. The schema rejects a plan where a person changes look inside one location.
3. Estimated cost per cost mode is shown before any paid call, and the budget guard stops over-budget runs.
4. `story_gift` and `single_take` still work unchanged.