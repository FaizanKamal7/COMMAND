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
# These two can also be typed on the Settings page (keys.py). A key saved there wins and works without a restart,
# so always read them as config.NAME at the moment of the call.
OPENROUTER_API_KEY = secret("OPENROUTER_API_KEY")
FAL_KEY = secret("FAL_KEY")
GEMINI_TEXT_MODEL = os.getenv("GEMINI_TEXT_MODEL") or "gemini-3.8-flash"
# Which AI writes the texts first: "claude" or "gemini". The other one is the backup if the first one fails.
TEXT_AI = (os.getenv("TEXT_AI") or "claude").strip().lower()
IMAGE_MODEL = os.getenv("IMAGE_MODEL") or "gemini-nano-banana-3"
VIDEO_MODEL = os.getenv("VIDEO_MODEL") or "gemini-omni-1.2-flash"
# The address of the app on a server, for example bots.example.com. There is no sign-in: whoever knows it can use the app.
DOMAIN = (os.getenv("DOMAIN") or "").strip().lower().split("://")[-1].split("/")[0].split(":")[0]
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
# Resolution of the AI clips until you choose another one on the Settings page.
CLIP_RESOLUTION = os.getenv("CLIP_RESOLUTION") or "720p"
# Seconds between two looks at a clip that is being made, and how long to keep looking before the run stops (it can go on later).
VIDEO_POLL = float(os.getenv("VIDEO_POLL") or "10")
VIDEO_WAIT = float(os.getenv("VIDEO_WAIT") or "900")
# One shared monthly budget for every video style (US dollars).
VIDEO_MONTHLY_BUDGET_USD = float(os.getenv("VIDEO_MONTHLY_BUDGET_USD") or "5.50")

# Estimated US dollars per call, used by the budget guard before a call is made. The ledger stores the real cost
# where the API reports it. Check these against https://ai.google.dev/pricing now and then.
CALL_PRICES = {
    "idea": float(os.getenv("PRICE_IDEA") or "0.05"),
    "image": float(os.getenv("PRICE_IMAGE") or "0.0336"),
    "vision": float(os.getenv("PRICE_VISION") or "0.01"),
    "tts": float(os.getenv("PRICE_TTS") or "0.002"),
}


# ---- video models (prices.py) ----
def _model(name, durations, resolutions, skus, switch=True):
    """The fields of OpenRouter's model list that the app uses. switch: the model can be told to make no sound."""
    return {"name": name, "supported_durations": list(durations), "supported_resolutions": resolutions, "generate_audio": True,
            "supported_aspect_ratios": ["9:16"], "supported_frame_images": ["first_frame"], "pricing_skus": skus,
            "audio_switch": switch}


# The OpenRouter models to offer, with the prices of 26 December 2026. The app loads fresh prices once a day from
# https://openrouter.ai/api/v1/videos/models ; this table is used only while that list has never been loaded.
VIDEO_MODELS = {
    "bytedance/seedance-2.0-fast": _model("Seedance 2.0 Fast", range(4, 16), ["480p", "720p"], {
        "video_tokens": "0.0000056", "video_tokens_without_audio": "0.0000056"}),
    "bytedance/seedance-2.0": _model("Seedance 2.0", range(4, 16), ["480p", "720p", "1080p", "4K"], {
        "video_tokens": "0.000007", "video_tokens_without_audio": "0.000007", "video_tokens_1080p": "0.0000077",
        "video_tokens_4k": "0.000004"}),
    "bytedance/seedance-2.5-flash": _model("Seedance 2.5 Flash", range(4, 31), ["480p", "720p"], {
        "video_tokens": "0.000007", "video_tokens_without_audio": "0.000007"}),
    "google/veo-3.1-lite": _model("Veo 3.1 Lite", (4, 6, 8), ["720p", "1080p"], {
        "duration_seconds_with_audio": "0.08", "duration_seconds_without_audio": "0.05",
        "duration_seconds_with_audio_720p": "0.05", "duration_seconds_without_audio_720p": "0.03"}),
    "google/veo-3.1-fast": _model("Veo 3.1 Fast", (4, 6, 8), ["720p", "1080p", "4K"], {
        "duration_seconds_with_audio": "0.12", "duration_seconds_without_audio": "0.10",
        "duration_seconds_with_audio_720p": "0.10", "duration_seconds_without_audio_720p": "0.08",
        "duration_seconds_with_audio_4k": "0.30", "duration_seconds_without_audio_4k": "0.25"}),
    "google/veo-3.1": _model("Veo 3.1", (4, 6, 8), ["720p", "1080p", "4K"], {
        "duration_seconds_with_audio": "0.40", "duration_seconds_without_audio": "0.20",
        "duration_seconds_with_audio_4k": "0.60", "duration_seconds_without_audio_4k": "0.40"}),
    "alibaba/wan-3.0": _model("Wan 3.0", range(2, 31), ["480p", "720p", "1080p"], {
        "duration_seconds_480p": "0.05", "duration_seconds_720p": "0.1", "duration_seconds_1080p": "0.2"}),
    "google/gemini-omni-1.2-flash": _model("Gemini Omni 1.2 Flash", range(3, 16), ["360p", "720p", "1080p", "4K"], {
        "duration_seconds_with_audio": "0.104256", "duration_seconds_with_audio_360p": "0.023172",
        "duration_seconds_with_audio_720p": "0.069504", "duration_seconds_with_audio_4k": "0.208512"}, switch=False),
    "x-ai/grok-imagine-video-1.5-lite": _model("Grok Imagine 1.5 Lite", range(1, 16), ["480p", "720p", "1080p"], {
        "cents_per_image_input": "1", "cents_per_video_output_second_480p": "2", "cents_per_video_output_second_720p": "3",
        "cents_per_video_output_second_1080p": "14"}),
}
# Used for videos in which every shot is a clip, until another model is chosen on the Settings page.
CHEAP_VIDEO_MODEL = "google/veo-3.1-lite"
# Shown next to every model whose id starts like this. Live test on 27 December 2026: Seedance 2.0 Fast refused a picture of a
# man that Gemini had made ("may contain real person"). The other Seedance models were not tested.
VIDEO_WARNINGS = {"bytedance/seedance": "may refuse pictures of people"}
# fal.ai, only offered with FAL_KEY. fal's own pages name two prices for 1080p ($0.04 and $0.06); this is the higher one.
FAL_MODEL = "fal-ai/ltx-2.3/image-to-video/fast"
FAL_PRICES = {"1080p": 0.06, "1440p": 0.12, "2160p": 0.24}  # per second


def live_media() -> bool:
    """True if pictures, clips and voices really come from Google. False in dry run or without a key."""
    return bool(GEMINI_API_KEY) and not DRY_RUN


def free_video() -> bool:
    """True if no clip may cost money: dry run, or no key of any video service."""
    return DRY_RUN or not (GEMINI_API_KEY or OPENROUTER_API_KEY or FAL_KEY)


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
