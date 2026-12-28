# Bot Control

One app for all your bots. Each business or project is a **workspace** with its own bots and its own data. You approve every result.

## Start on Windows

Double-click `start.bat`. The first start downloads packages and takes a minute or two. Then the browser opens the app.
Keep the black window open: closing it stops the bots. If something goes wrong, the reason is in `start.log`.

In VS Code, clicking `start.bat` only opens it as text. To run it, open it and choose Terminal > Run Active File.

## How it is separated

| Part | What it is |
|---|---|
| Workspace | One business or project. Its data is one file: `data/<workspace>.db` |
| Manager | Takes a task in your words and gives it to the right bot in the same workspace |
| Bot | One job, its own permissions, a daily run limit, a monthly AI budget and a pause button |
| System page | Computer, address, memory, disk, AI model, and the runs, tokens and cost of every bot |

The permissions are checked in the app each time a bot uses the AI, products, stock, outbox or another bot. They are not a security sandbox: someone who writes Python code for a bot could go around them.

## Add things

- **A new project:** choose "New workspace" in the list at the top.
- **A simple bot:** press "Add bot" and describe its job. No code needed.
- **A bot with its own steps:** copy `workspaces/engraving` to a new folder and change `bots.py`.

## Make videos

1. **Business** page: write your business name, style and story themes, and add photos of your real product.
2. **Video maker > Single clip**: choose how to make the video, then press Create video.

| Way | Cost per video | What you do |
|---|---|---|
| Automatic AI video | about $0.65 (2 s picture + 8 s clip, 720p) | Only approve |
| Moving photo | about $0.09 | Only approve. The picture moves slowly, people in it do not |

The text on screen and the end card are added on this computer for free. Nothing is paid before you approve the idea.
To get a new idea on its own every few days, open the Map, choose Video maker, then the kind of video, and set the number of days. The app must be running.
The prepared ideas are in `workspaces/engraving/ideas.py`.

## Edit a finished video

The **Videos** page shows every finished video with all its versions. Editing happens on your computer: it costs nothing
and never calls an AI, and the videos are not sent to any other server.

1. Build the editor once, and again after a fresh checkout. This needs Node.js and internet, and takes a few minutes:

       .venv\Scripts\python editor/build.py

2. **Videos > Edit in browser editor** opens the video as separate pieces: pictures, clips, voice, captions, end card, music.
3. **Save** makes a new version. Older versions are never overwritten.
4. **Make final video** exports the MP4 in the browser. The app checks it (size, 30 fps, H.264 and AAC, length), sets the
   loudness to -14 LUFS and also makes the version without music. Keep the tab open and visible until it is done.

You need Chrome or Edge on a computer, and the app must be opened at `http://localhost` or over `https`.
**Download Kdenlive project** is the backup: the cuts, sounds and texts for a normal editing program.
A video made before this page existed opens as one piece, so its captions cannot be changed.
The editor is [FreeCut](https://github.com/walterlow/freecut) (MIT). Every library in it is listed in `THIRD_PARTY_LICENSES.md`.

## Video styles

Every kind of video is a **style**: one folder in `workspaces/engraving/styles/`. Each style has its own bot.

| Style | What it makes |
|---|---|
| `single_take` | **Single clip**, described above: a front picture (2 s), an engraving picture that becomes a clip as long as the spoken line, three lines of text. Pictures are checked and remade up to twice. |
| `story_gift` | **Story video**: a 22-30 s gift story in 7 scenes (hook, problem, discovery, product, engraving, reaction, payoff) with German voiceover, word-by-word captions and an end card. |
| `ugc_story` | **UGC story**: a 25-35 s story for any product, from a template: gift story, everyday carry or maker process. Paid runs are on. |
| `brand_ad` | **Branded ad**: a premium commercial of about 15 s for any product: opening, gift, engraving, change, hero. Real clips with their own sound, music, short texts, no voiceover. |
| `strap_swap_asmr`, `pov_text_only`, `unboxing` | Ideas for later. Only a description, no bot yet. |

### Video maker: the kind of video, then the product

The page **Video maker** holds every kind of video: branded commercial, UGC story, single clip and story video. Choose the kind, then the
product and the few details, and press **Create video**. It shows about what the video costs, if that is known. The app asks you at every step.
Every run has a number, for example #12. It is at the top of the run, in every list, and in the strip at the top of every page while the run
is working or waits for you.

A **branded ad** needs a product with at least two photos and an approved cast of the kind Couple. You approve the plan (engraving, German
texts, every prompt), the five pictures, the five clips and the finished ad. Nothing is paid before the plan is approved. With Veo 3.1 Lite it
costs about $1.30. Every picture gets your product photos and the earlier pictures as references, so people, clothes, watch and product stay
the same. If the engraving is on the inner side of a strap, it is shown before the strap is worn; choose **On the outside** only for products
you really engrave there. This ad lives from its music: keep a track with the mood `elegant` on the Music page.

The types of ad are data in `workspaces/engraving/styles/brand_ad/style.yaml`: copy the block under `types` for a new one.

### Make a story video

1. **Catalog** page: add your real straps with 2-4 photos each (outer side, inner side, buckle). Paid videos use only
   straps with at least two photos.
2. **Catalog** page: create a cast (for example `cast_couple_30s_01`), make or upload a front portrait and a half-body
   shot of each person, approve every picture, then approve the cast.
3. **Video maker > Story video**: choose a cost mode and press Create video. You then approve, in this order: the experiment
   (angle, hook, tone, occasion, cast, strap), the script, each scene picture, the voice, each clip and its start
   point, and the final video. Only then does it go to the Outbox. Post it by hand with TikTok's AI label on.
4. **Experiments** page: after posting, enter views, watch time, likes, comments, shares and saves. The next
   experiments lean towards what worked (70%) and keep trying what was used least (30%).

| Cost mode | Clips | About per video |
|---|---|---|
| full | hook and reaction | $0.33 plus two clips |
| lean | reaction only | $0.33 plus one clip |
| stills_only | none, the pictures move slowly | $0.33 |

All video styles share one monthly budget (Experiments page). Before every paid step the app checks what is left;
if it is not enough, the run stops and offers a cheaper cost mode. Story video starts a new idea on its own every 6
days (change it on the Map). Every paid call is in the cost ledger on the Experiments page.

Rules the code enforces for story videos: no prices, discounts or delivery promises; no exclamation marks in the
voice; no superlatives about the product; no customers, reviews or ratings; Apple only as "passend für Apple Watch";
"für fast jede Uhr" only for straps marked that way; only the engraving scene shows text; the label "Szene
nachgestellt" is always on screen; the end card always says "Nur das Armband – Uhr nicht enthalten".

### Make a UGC story

1. **Catalog** page: add products of any category (strap, wallet, key fob, pet collar, tumbler, other). Everything except
   straps also needs its size, where the engraving goes, how it looks and how the product is held.
2. **Catalog > Real footage**: add your own videos and photos (laser, hands, box, finished engraving). Film upright. They are
   used before AI pictures. With a finished engraving, write its exact text: the script then uses the same words.
3. **Video maker > UGC story**. The cost mode `video` is chosen first: every picture becomes a real video clip, and in the
   first scene the person says the line with moving lips. It costs about $2 with Veo 3.1 Lite. `stills_only` makes moving pictures
   without any video clip (about $0.70). With `DRY_RUN=1` everything is a free placeholder.
   `dry_run_only: true` in the style's `style.yaml` locks paid runs again.
4. You approve the experiment, the plan, one picture per place, every shot, every AI clip, and the video. In a dry run the voice,
   the AI pictures and the AI clips are placeholders, and the video stays on the Videos page. In a paid run you also approve every
   spoken line, and the finished video goes to the outbox.

The **critic** rewrites shots that AI gets wrong (buckling, pouring, handing over, floating objects) and shows what it changed.
The plan is refused if clothes change within one place, an object skips a step, or a text breaks the rules for prices, reviews
and brands. The **bible** of a plan (people and clothes, places, objects, light, camera) is added to every picture prompt by the
app. A paid maker video waits until there is a real clip of the laser for the product.

**Checks** (paid runs only): a vision model looks at every AI picture (hands, product, size, face, clothes, unwanted text, the
engraving letter by letter) and at three frames of every AI clip (does something change, warp, appear or disappear). If something
is wrong, it is made again once. After that you see it with the reason. If the AI spells the engraving wrong twice, the app writes
the text on your real product photo instead. In a paid run a real shot that is still missing becomes an AI picture with a warning,
except the laser.

**The edit:** the hook builds up in rows of big, italic and small words, then one word at a time. The end card shows your real
product photo while the shop name and the address are typed; at Christmas it snows. Everything stays editable in the browser editor.
A person who says a whole line to the camera is heard with the sound of the clip, so the lips match. The other scenes have the
voiceover, so the two voices can sound a little different. If the engraving changes in a clip twice, the video keeps the picture.
**Edit this video** on the approval page, or the Videos page, opens the finished video for editing: texts, cuts, voice and music.

**Sound effects:** put your own files into `data/files/engraving/sfx/`, named `box_lid`, `paper` or `laser_hum` (MP3, WAV, M4A,
OGG, FLAC; several with `box_lid-2` and so on). Room sound from `sfx/ambience/` is used too. Without a file there is no sound.

The templates are data in `workspaces/engraving/styles/ugc_story/style.yaml`. Your footage is in `data/files/engraving/footage/`.
The video model of each cost mode is shared with Story video (Settings page).

### Choose the video model

- **Settings** page: the default model and resolution for the Single clip and for each cost mode of Story video, and the
  keys. **Compare models** page: one picture and one motion text, made by two or three models next to each other.
- Story video: choose another model for one clip at the voice step (before it is paid) or when you make a clip again.
- Every option shows the price for exactly this clip. The paid length is the scene plus 0.5 s, rounded up to a length the
  model can make. In a Single clip the length follows the spoken line.
- Prices come from OpenRouter once a day; `VIDEO_MODELS` in `app/config.py` is the fallback table and the list of models.
  The ledger stores the real cost. fal.ai names no cost, so there the estimate is booked and marked.
- Clips of Story video have no sound. For a quiet room sound, put free audio files (MP3, WAV, M4A, OGG, FLAC) into
  `data/files/engraving/sfx/ambience/`. Each video uses one of them; with an empty folder there is none.
- The Single clip only offers models that make sound, because the video model speaks the narrator.
- If the app stops while a clip is being made, press "Try this step again" or "Make again" without changing anything: the
  same job is picked up and not paid twice.

### Background music

The **Music** page is your own library. The script picks only a mood (warm, romantic, funny, cosy, uplifting, elegant or
christmas; you can change it when you approve the script). The app takes the kept track of that mood that was used
least and fits it to the video. Without a fitting track the video is made without music, with a warning.

- **Upload (free, the default):** make an instrumental track on acemusic.ai with the model **ACE-Step 1.5** and add the file. Songs
  from their other models may not be used commercially on the free plan, so the form refuses them. It relies on what
  you choose there: the app cannot hear which model made a file.
- **Lyria 3 clip, free:** through OpenRouter, with a price limit of $0. On 26 December 2026 OpenRouter answered that the
  model is not available for free. `tools/test_lyria.py` tries it again.
- **Lyria 3 clip, paid ($0.04):** only after you switch on "Allow paid music". It counts in the video budget. Lyria
  tracks carry Google's inaudible SynthID watermark.
- **ACE-Step on this computer:** appears when its server answers on `http://127.0.0.1:8001` (`ACESTEP_URL`). Not tried yet.

MusicGen, Stable Audio Open and YuE may not be used commercially and are refused. Prompts are made of fixed words, so
they never name an artist or a song.

Each track is a folder in `data/files/<workspace>/music/` with the original file, `track.wav` (-14 LUFS, loops without a
gap, at most 60 seconds) and `music.yaml` (mood, speed, source, prompt, licence, cost, date). In a video the music is
about 24 dB under the voice, 18 dB in pauses and 12 dB on the end card. Every video with music is also saved
without it: use "Download without music" in the Outbox when you want a song from TikTok's Commercial Music Library.

### Try everything for free: dry run

Set `DRY_RUN=1` in `.env` (or run without a Google key). The story bot then uses the example script from
`styles/story_gift/example.json`, placeholder pictures, a silent placeholder clip and a stand-in voice that beeps
once per word, and builds the whole 1080x1920 video. Nothing is paid. The test
`tests/test_story_gift.py::test_dry_run_builds_the_example_video` does exactly this.

### Add a new style

1. Copy a folder in `workspaces/engraving/styles/`, for example `story_gift`, to a new name such as `unboxing`.
2. `style.yaml`: set `name` (the folder name), `description`, `status: active`, the `scenes` (id, role, type, min and
   max seconds), `cost_modes` and, if it uses experiments, `variants`.
3. `idea_prompt.md`: the instructions for the idea model, in English. Viewer-facing text must be German.
4. `schema.json`: the JSON the idea model must return. The app checks every answer against it.
5. `recipe.py`: a `make_bot(style)` function that returns the bot: its steps, approvals and how the video is edited.
   Reuse the pieces: `app/editor.py` (Ken Burns, clips, captions, end card, sound), `app/tts.py` (voice),
   `workspaces/engraving/realism.py` (rules added to every prompt), `qc.py` (picture checks), `compliance.py`
   (text rules) and `experiments.py` (picking variants).
6. Restart the app. The style appears as a new bot. Nothing in `app/` needs to change.

A folder whose `style.yaml` says `status: stub` is listed on the Experiments page but makes no bot.

## Turn on the AI

Add a key to `.env` and restart the app:

- `GEMINI_API_KEY`: pictures, videos, voices, picture checks and texts. Get it at aistudio.google.com. Pictures and videos need billing on the Google project.
- `CLAUDE_API_KEY`: an OpenRouter key (starts with `sk-or-`). Claude Sonnet 5.5 then writes the texts, and Gemini is the backup if that call fails. Set `TEXT_AI=gemini` to swap them.
- `ANTHROPIC_API_KEY`: optional, a direct Anthropic key. Used for Claude only if there is no OpenRouter key.

### Keys from the Settings page

`OPENROUTER_API_KEY` and `FAL_KEY` can be typed on the Settings page. They are saved encrypted in
`data/keys.env`, readable only by the user the app runs as, work at once and win over `.env`. The master key
(`KEYS_MASTER_KEY`) is in `.env` or Secret Manager, never in the data folder. On your own computer the app makes it by itself.
On a server do this once:

    docker compose exec app python -c "from app import vault; print(vault.new_master())"

Put the result in the server's `.env` as `KEYS_MASTER_KEY=...` and run `docker compose up -d`. Leave `keys.env` out of
backups. If the master key is lost, type the keys again.

On a Google Cloud machine you can keep the keys out of `.env`: set `SECRET_MANAGER_PROJECT` and store secrets named
`GEMINI_API_KEY` and `ANTHROPIC_API_KEY` in Secret Manager. Keys are never written into the code.

Without a key, the app uses prepared texts and free example pictures.
Costs on screen are estimates from the prices in `app/config.py`. A bot can go slightly over its budget, because the cost of a call is known only afterwards. Set a spending limit at Google or Anthropic too.

## Where things are

| File | What it does |
|---|---|
| `workspaces/engraving/bots.py` | The engraving bots, their steps and prompts |
| `app/bots.py` | Workspaces, the manager and the bots you make on screen |
| `app/flows.py` | Runs the bots and checks permissions and budgets |
| `workspaces/engraving/video.py` | The Single clip (single_take) and its steps |
| `workspaces/engraving/styles/` | One folder per video style |
| `workspaces/engraving/catalog.py` | Straps (`products.yaml` on the data volume) and the cast library |
| `workspaces/engraving/realism.py`, `qc.py`, `compliance.py`, `experiments.py` | Prompt rules, picture checks, text rules, experiment picker |
| `workspaces/engraving/critic.py`, `footage.py` | What AI shots may not show and how it is fixed; your own videos and photos |
| `app/styles.py` | Loads the style folders |
| `app/editor.py`, `app/endcard.py`, `app/tts.py`, `app/vision.py`, `app/dryrun.py` | Story editing, animated end card, voice, picture checks, free placeholders |
| `app/vault.py`, `app/keys.py` | Keys from the environment or Secret Manager; keys saved on the Settings page |
| `app/prices.py`, `app/providers.py`, `app/compare.py` | Video models and prices, OpenRouter and fal.ai, the comparison page |
| `app/music.py`, `app/music_providers.py`, `app/music_api.py` | Music library, where tracks come from, the Music page |
| `app/ai.py` | The call to Gemini or Claude for texts |
| `app/media.py` | Pictures, videos and the text on screen |
| `app/timeline.py`, `app/render.py` | The timeline file of a video (`files/videos/<run>/v0001.json`) and the renderer that makes the MP4 from it |
| `app/video_api.py`, `app/freecut.py`, `app/finish.py`, `app/kdenlive.py` | The Videos page, the browser editor's project file, final checks and loudness, Kdenlive export |
| `editor/` | Builds the browser editor into `app/static/freecut` |
| `app/db.py` | Storage |
| `app/host.py` | Facts for the System page |
| `app/main.py` | Web server |
| `app/static/index.html` | The screens |

## What it does not do yet

- It does not post to TikTok, Vinted or Alibaba, and it does not receive messages from them.
- The checks compare numbers and a list of risky words. They can miss things, so read before you approve.

## Put it on a server

You need a Linux server with Docker, and a domain that points to it.

1. Copy this folder to the server, without `.venv`.
2. Copy `.env.example` to `.env`. Set `DOMAIN`, `HOST_LABEL` and `GEMINI_API_KEY`.
3. Run `docker compose up -d --build`.
4. Open `https://your-domain`. There is no sign-in: everyone who knows the address can start paid runs, change settings and see
   your data. Keep the budgets low, set a spending limit at Google and OpenRouter, or allow only your own IP address in the firewall.

### Deploy changes

From this folder on your PC:

    powershell -ExecutionPolicy Bypass -File .\deploy.ps1

It uploads the code, rebuilds the app and checks that it answers. It stops if a bot is working, never touches `.env` or
your data, and puts the old version back if the new one does not start. Add `-Check` to only build and list the package.

## Tests

    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest
