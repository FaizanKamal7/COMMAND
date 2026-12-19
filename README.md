# Engraving Ops

Creates ads, drafts customer replies and checks engraving orders. You approve every result.

## Start on Windows

1. Install Python 3.11 or newer.
2. Double-click `start.bat`. The browser opens http://localhost:8000.

In VS Code, open this folder, run `start.bat` once, close it, then press F5.

## Turn on the real AI

Put your Anthropic API key in `.env` as `ANTHROPIC_API_KEY` and restart. Without a key, the app uses fixed sample text.

## Where things are

| File | What it does |
|---|---|
| `app/flows.py` | The flows: every box on the screen is one function |
| `app/ai.py` | Prompts and the call to Claude |
| `app/db.py` | Products, runs and outbox (SQLite, in `data/`) |
| `app/main.py` | Web server and sign-in |
| `app/static/index.html` | The screen |

## What it does not do yet

- It does not post to TikTok, Vinted or Alibaba, and it does not receive messages from them. You paste messages in, and copy results from the outbox.
- It writes the video prompt but does not create the video.
- The fact check compares numbers and a list of risky words. It can miss things, so read before you approve.
- The product check only sees whether safety documents are entered. It does not judge whether they are valid.

## Put it on a server

You need a Linux server with Docker, and a domain that points to it.

1. Copy this folder to the server.
2. Copy `.env.example` to `.env`. Set `APP_PASSWORD`, `DOMAIN` and `ANTHROPIC_API_KEY`.
3. Run `docker compose up -d --build`.
4. Open `https://your-domain` and sign in.

Your data is in the Docker volume `data`. Back it up.

## Tests

    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest
