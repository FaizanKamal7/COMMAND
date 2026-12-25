"""single_take: the original video bot, unchanged. Its steps, prompts and editing are in workspaces/engraving/video.py
and app/media.py (cut). The bot id stays "videos", so its history, settings and lessons carry over."""
from workspaces.engraving import video


def make_bot(style) -> dict:
    return dict(video.BOT)
