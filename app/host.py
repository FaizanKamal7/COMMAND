"""Facts about where the app runs and what it uses. Everything here is measured, not assumed."""
import os
import platform
import shutil
import socket
import time
from pathlib import Path

import psutil

from . import config


def deployed() -> int:
    """When deploy.ps1 last put new code on this server, in seconds since 1970. 0 on your own computer. A restart does not change it."""
    try:
        return int((config.ROOT / "app" / "DEPLOYED").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def info(address: str) -> dict:
    proc = psutil.Process()
    docker = Path("/.dockerenv").exists()
    disk = shutil.disk_usage(config.DATA)
    return {
        "name": config.HOST_LABEL or socket.gethostname(),
        "label_set": bool(config.HOST_LABEL),
        "system": "Docker container" if docker else f"{platform.system()} {platform.release()}",
        "address": address,
        "private": not config.DOMAIN,
        "python": platform.python_version(),
        "folder": str(config.ROOT),
        "process": os.getpid(),
        "deployed": deployed(),
        "uptime": int(time.time() - proc.create_time()),
        "memory_mb": round(proc.memory_info().rss / 1e6),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "model": config.text_model(),
        "live_media": config.live_media(),
        "dry_run": config.DRY_RUN,
        "image_model": config.IMAGE_MODEL,
        "video_model": config.VIDEO_MODEL,
        "hosting_monthly": config.HOSTING_MONTHLY,
    }
