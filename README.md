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
2. **Bots > Video maker**: choose how to make the video, then press Run bot.

| Way | Cost per video | What you do |
|---|---|---|
| Automatic AI video | about $0.65 (2 s picture + 8 s clip, 720p) | Only approve |
| Moving photo | about $0.09 | Only approve. The picture moves slowly, people in it do not |

The text on screen and the end card are added on this computer for free. Nothing is paid before you approve the idea.
To get a new idea on its own every few days, open the Map, choose Video maker and set the number of days. The app must be running.
The prepared ideas are in `workspaces/engraving/ideas.py`.

## Video styles

Every kind of video is a **style**: one folder in `workspaces/engraving/styles/`. Each style has its own bot.

| Style | What it makes |
|---|---|
| `single_take` | The Video maker above: a front picture (2 s), an engraving picture that becomes an 8-second clip, three lines of text. Pictures are checked and remade up to twice. |
| `story_gift` | **Story video**: a 22-30 s gift story in 7 scenes (hook, problem, discovery, product, engraving, reaction, payoff) with German voiceover, word-by-word captions and an end card. |
| `strap_swap_asmr`, `pov_text_only`, `unboxing` | Ideas for later. Only a description, no bot yet. |

### Make a story video

1. **Catalog** page: add your real straps with 2-4 photos each (outer side, inner side, buckle). Paid videos use only
   straps with at least two photos.
2. **Catalog** page: create a cast (for example `cast_couple_30s_01`), make or upload a front portrait and a half-body
   shot of each person, approve every picture, then approve the cast.
3. **Bots > Story video**: choose a cost mode and press Run bot. You then approve, in this order: the experiment
   (angle, hook, tone, occasion, cast, strap), the script, each scene picture, the voice, each clip and its start
   point, and the final video. Only then does it go to the Outbox. Post it by hand with TikTok's AI label on.
4. **Experiments** page: after posting, enter views, watch time, likes, comments, shares and saves. The next
   experiments lean towards what worked (70%) and keep trying what was used least (30%).

| Cost mode | Clips | About per video |
|---|---|---|
| full | hook and reaction | $1.45 |
| lean | reaction only | $0.89 |
| stills_only | none, the pictures move slowly | $0.33 |

All video styles share one monthly budget (Experiments page). Before every paid step the app checks what is left;
if it is not enough, the run stops and offers a cheaper cost mode. Story video starts a new idea on its own every 6
days (change it on the Map). Every paid call is in the cost ledger on the Experiments page.

Rules the code enforces for story videos: no prices, discounts or delivery promises; no exclamation marks in the
voice; no superlatives about the product; no customers, reviews or ratings; Apple only as "passend für Apple Watch";
"für fast jede Uhr" only for straps marked that way; only the engraving scene shows text; the label "Szene
nachgestellt" is always on screen; the end card always says "Nur das Armband – Uhr nicht enthalten".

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

On a Google Cloud machine you can keep the keys out of `.env`: set `SECRET_MANAGER_PROJECT` and store secrets named
`GEMINI_API_KEY`, `ANTHROPIC_API_KEY` and `APP_PASSWORD` in Secret Manager. Keys are never written into the code.

Without a key, the app uses prepared texts and free example pictures.
Costs on screen are estimates from the prices in `app/config.py`. A bot can go slightly over its budget, because the cost of a call is known only afterwards. Set a spending limit at Google or Anthropic too.

## Where things are

| File | What it does |
|---|---|
| `workspaces/engraving/bots.py` | The engraving bots, their steps and prompts |
| `app/bots.py` | Workspaces, the manager and the bots you make on screen |
| `app/flows.py` | Runs the bots and checks permissions and budgets |
| `workspaces/engraving/video.py` | The Video maker (single_take) and its steps |
| `workspaces/engraving/styles/` | One folder per video style |
| `workspaces/engraving/catalog.py` | Straps (`products.yaml` on the data volume) and the cast library |
| `workspaces/engraving/realism.py`, `qc.py`, `compliance.py`, `experiments.py` | Prompt rules, picture checks, text rules, experiment picker |
| `app/styles.py` | Loads the style folders |
| `app/editor.py`, `app/tts.py`, `app/vision.py`, `app/dryrun.py` | Story editing, voice, picture checks, free placeholders |
| `app/vault.py` | Keys from the environment or Secret Manager |
| `app/ai.py` | The call to Gemini or Claude for texts |
| `app/media.py` | Pictures, videos and the text on screen |
| `app/db.py` | Storage |
| `app/host.py` | Facts for the System page |
| `app/main.py` | Web server and sign-in |
| `app/static/index.html` | The screens |

## What it does not do yet

- It does not post to TikTok, Vinted or Alibaba, and it does not receive messages from them.
- The checks compare numbers and a list of risky words. They can miss things, so read before you approve.

## Put it on a server

You need a Linux server with Docker, and a domain that points to it.

1. Copy this folder to the server, without `.venv`.
2. Copy `.env.example` to `.env`. Set `APP_PASSWORD`, `DOMAIN`, `HOST_LABEL` and `GEMINI_API_KEY`.
3. Run `docker compose up -d --build`.
4. Open `https://your-domain` and sign in.

### Deploy changes

From this folder on your PC:

    powershell -ExecutionPolicy Bypass -File .\deploy.ps1

It uploads the code, rebuilds the app and checks that it answers. It stops if a bot is working, never touches `.env` or
your data, and puts the old version back if the new one does not start. Add `-Check` to only build and list the package.

## Tests

    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest
