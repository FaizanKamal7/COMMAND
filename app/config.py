import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    """Read .env without overriding variables that are already set."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_env()

from .vault import secret  # noqa: E402  (needs the .env values first)

# Claude through OpenRouter (key starts with sk-or-). It is used before a direct Anthropic key.
CLAUDE_API_KEY = secret("CLAUDE_API_KEY")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL") or "anthropic/claude-sonnet-5.5"
ANTHROPIC_API_KEY = secret("ANTHROPIC_API_KEY")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL") or "claude-sonnet-5-5"
GEMINI_API_KEY = secret("GEMINI_API_KEY")
GEMINI_TEXT_MODEL = os.getenv("GEMINI_TEXT_MODEL") or "gemini-3.8-flash"
# Which AI writes the texts first: "claude" or "gemini". The other one is the backup if the first one fails.
TEXT_AI = (os.getenv("TEXT_AI") or "claude").strip().lower()
IMAGE_MODEL = os.getenv("IMAGE_MODEL") or "gemini-nano-banana-3"
VIDEO_MODEL = os.getenv("VIDEO_MODEL") or "gemini-omni-1.2-flash"
APP_USER = os.getenv("APP_USER") or "admin"
APP_PASSWORD = secret("APP_PASSWORD")
HOST_LABEL = os.getenv("HOST_LABEL", "")
# Fixed cost of the computer this runs on, in US dollars a month. 0 on your own PC.
HOSTING_MONTHLY = float(os.getenv("HOSTING_MONTHLY") or "0")
DATA = Path(os.getenv("DATA_DIR") or ROOT / "data")
# Pause between steps so you can watch a bot work. Set to 0 for full speed.
STEP_DELAY = float(os.getenv("STEP_DELAY") or "0.7")

# US dollars per million tokens (input, output), checked 25 December 2026. Gemini 3.8 Flash is listed at its price from
# 1 January 2027 (until then Google charges half):
# https://platform.claude.com/docs/en/about-claude/pricing and https://aistudio.google.com/docs/pricing
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "anthropic/claude-sonnet-5.5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0),
          "gemini-3.8-flash": (1.50, 7.50), "gemini-3.5-flash-lite": (0.30, 2.50)}


def _flag(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


# Dry run: no paid call at all. Placeholder pictures, a silent placeholder clip, a local voice stub and a fixed idea.
DRY_RUN = _flag("DRY_RUN")

# ---- multi-scene videos ----
VISION_MODEL = os.getenv("VISION_MODEL") or GEMINI_TEXT_MODEL
TTS_MODEL = os.getenv("TTS_MODEL") or "gemini-3.8-flash-tts"
TTS_VOICE = os.getenv("TTS_VOICE") or "Aoede"
# How the speaking style reaches the voice model: "none" (only the line is sent; the fixed voice carries the tone),
# "prefix" (style written before the line) or "system" (system instruction). The live Gemini TTS model refuses system
# instructions and read prefixed styles aloud, so "none" is the default.
TTS_STYLE_MODE = os.getenv("TTS_STYLE_MODE") or "none"
# The most reference pictures the picture model accepts in one call.
IMAGE_MAX_REFS = int(os.getenv("IMAGE_MAX_REFS") or "6")
# Length of one AI clip in seconds. 8 s at 720p is what the price estimates below assume.
CLIP_SECONDS = int(os.getenv("CLIP_SECONDS") or "8")
CLIP_RESOLUTION = os.getenv("CLIP_RESOLUTION") or "720p"
# One shared monthly budget for every video style (US dollars).
VIDEO_MONTHLY_BUDGET_USD = float(os.getenv("VIDEO_MONTHLY_BUDGET_USD") or "5.50")

# Estimated US dollars per call, used by the budget guard before a call is made. The ledger stores the real cost
# where the API reports it. Check these against https://ai.google.dev/pricing now and then.
CALL_PRICES = {
    "idea": float(os.getenv("PRICE_IDEA") or "0.05"),
    "image": float(os.getenv("PRICE_IMAGE") or "0.0336"),
    "vision": float(os.getenv("PRICE_VISION") or "0.01"),
    "tts": float(os.getenv("PRICE_TTS") or "0.002"),
    "clip": float(os.getenv("PRICE_CLIP") or "0.556"),
}


def live_media() -> bool:
    """True if pictures, clips and voices really come from Google. False in dry run or without a key."""
    return bool(GEMINI_API_KEY) and not DRY_RUN


def text_models() -> list[tuple[str, str]]:
    """(service, model) for the texts, in the order they are tried. Empty means demo mode."""
    if DRY_RUN:
        return []
    claude = ([("openrouter", OPENROUTER_MODEL)] if CLAUDE_API_KEY.startswith("sk-or-")
              else [("anthropic", CLAUDE_MODEL)] if ANTHROPIC_API_KEY else [])
    gemini = [("gemini", GEMINI_TEXT_MODEL)] if GEMINI_API_KEY else []
    return gemini + claude if TEXT_AI == "gemini" else claude + gemini


def text_model() -> str:
    """The model that writes the texts first. Empty means demo mode."""
    return next((model for _, model in text_models()), "")


def cost(model: str, tokens_in: int, tokens_out: int) -> float:
    """Estimated cost. An unknown model is counted at the highest price listed here."""
    price_in, price_out = PRICES.get(model, max(PRICES.values()))
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000
