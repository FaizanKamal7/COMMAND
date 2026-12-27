"""The keys you type on the Settings page. They are kept in data/keys.env, encrypted with the master key of vault.py, readable
only by the user this app runs as. They win over .env and work at once: apply() puts them into config."""
import logging
import os
import subprocess
from pathlib import Path

import httpx

from . import config, vault

log = logging.getLogger("keys")
KEYS = {
    "OPENROUTER_API_KEY": dict(label="OpenRouter", use="Most video models, with one key.",
                               links=[["Make a key", "https://openrouter.ai/settings/keys"], ["Buy credits", "https://openrouter.ai/settings/credits"]]),
    "FAL_KEY": dict(label="fal.ai (optional)", use="Adds the model LTX-2.3 Fast.",
                    links=[["Make a key", "https://fal.ai/dashboard/keys"]]),
    "ACE_MUSIC_API_KEY": dict(label="ACE Music", use="For music.", links=[["Log in, then open the Developer page", "https://acemusic.ai"]]),
}


_problems: dict[str, str] = {}  # name -> why the saved key is not used


def path() -> Path:
    return config.DATA / "keys.env"


def _read() -> dict[str, str]:
    """name -> sealed value"""
    if not path().exists():
        return {}
    rows = (line.split("=", 1) for line in path().read_text(encoding="utf-8-sig").splitlines() if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip().strip("\"'") for k, v in rows if k.strip() in KEYS and v.strip()}


def _sealed(value: str) -> bool:
    return value.startswith("gAAAA")  # how every value from vault.seal() begins


def _only_me(file: Path) -> None:
    """Readable by this app's user only: mode 600, and on Windows the same with an access list."""
    os.chmod(file, 0o600)
    if os.name == "nt":
        user = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ['USERNAME']}"
        run = subprocess.run(["icacls", str(file), "/inheritance:r", "/grant:r", f"{user}:F"], capture_output=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        if run.returncode:
            raise ValueError("The key file could not be protected, so the key was not saved.")


def _write(rows: dict[str, str]) -> None:
    config.DATA.mkdir(parents=True, exist_ok=True)
    temp = path().with_suffix(".new")
    temp.unlink(missing_ok=True)
    try:
        os.close(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        _only_me(temp)  # before anything is written into it
        temp.write_text("# Encrypted by Bot Control. Leave this file out of backups; type the keys again instead.\n"
                        + "".join(f"{k}={v}\n" for k, v in rows.items()), encoding="utf-8")
        os.replace(temp, path())
    finally:
        temp.unlink(missing_ok=True)


def _ensure_master() -> None:
    """On your own computer the master key is made once and added to .env. On a server the app cannot write .env."""
    if vault.secret(vault.MASTER).strip():
        return
    env = config.ROOT / ".env"
    if not env.is_file() or not os.access(env, os.W_OK):
        raise ValueError(f"Keys cannot be encrypted yet: add the line {vault.MASTER}=... to the server's .env once and restart the app. "
                         "The README, section API keys, has the command that makes one.")
    master = vault.new_master()
    lines = env.read_text(encoding="utf-8-sig").splitlines()
    lines = [x for x in lines if x.split("=", 1)[0].strip() != vault.MASTER]
    env.write_text("\n".join([*lines, f"{vault.MASTER}={master}"]) + "\n", encoding="utf-8")
    os.environ[vault.MASTER] = master


def apply() -> None:
    """Use the saved keys. A key that somebody typed into the file by hand is encrypted first. A key that cannot be opened (or
    encrypted) is skipped, so .env still counts; the Settings page says why."""
    _problems.clear()
    for name, value in _read().items():
        try:
            if _sealed(value):
                setattr(config, name, vault.unseal(value))
            else:
                save(name, value)
        except (ValueError, OSError) as err:
            _problems[name] = f"The key in keys.env is not used. {err}"
            log.warning("%s: %s", name, _problems[name])


def _known(name: str) -> None:
    if name not in KEYS:
        raise LookupError("Unknown key.")


def save(name: str, value: str) -> None:
    _known(name)
    value = value.strip()
    if not 8 <= len(value) <= 400 or not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError("This does not look like a key. Copy it again, without spaces.")
    _ensure_master()
    _write({**_read(), name: vault.seal(value)})
    setattr(config, name, value)
    _problems.pop(name, None)


def remove(name: str) -> None:
    """Forget the saved key. A key in .env or Secret Manager counts again."""
    _known(name)
    _write({k: v for k, v in _read().items() if k != name})
    setattr(config, name, vault.secret(name))
    _problems.pop(name, None)


def public() -> list[dict]:
    """What the page may see: never a whole key."""
    saved = _read()
    out = []
    for name, k in KEYS.items():
        value = getattr(config, name)
        out.append({"name": name, "label": k["label"], "use": k["use"], "links": k["links"],
                    "masked": f"••••••••{value[-4:]}" if len(value) >= 12 else "••••••••" if value else "",
                    "problem": _problems.get(name, ""),
                    "source": "saved here" if name in saved and value and name not in _problems else "from .env" if value else ""})
    return out


async def test(name: str) -> str:
    """Ask the service if it knows the key. These calls only read; nothing is made."""
    _known(name)
    key = getattr(config, name)
    if not key:
        raise ValueError("Save a key first.")
    url, auth, params = {
        "OPENROUTER_API_KEY": ("https://openrouter.ai/api/v1/key", f"Bearer {key}", {}),
        "FAL_KEY": ("https://api.fal.ai/v1/models/pricing", f"Key {key}", {"endpoint_id": config.FAL_MODEL}),
        "ACE_MUSIC_API_KEY": ("https://api.acemusic.ai/v1/tasks", f"Bearer {key}", {"limit": "1"}),
    }[name]
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.get(url, params=params, headers={"Authorization": auth})
    except httpx.HTTPError as err:
        raise ValueError(f"{KEYS[name]['label']} could not be reached ({type(err).__name__}). Try again.") from err
    if res.status_code in (401, 403):
        raise ValueError(f"{KEYS[name]['label']} does not accept this key.")
    if res.status_code >= 400:
        raise ValueError(f"{KEYS[name]['label']} answered with error {res.status_code}. The key was not checked.")
    if name == "OPENROUTER_API_KEY":
        try:
            left = res.json()["data"].get("limit_remaining")
        except (ValueError, KeyError, AttributeError, TypeError):
            left = None
        return "The key works. " + (f"Its own limit has ${left:.2f} left." if isinstance(left, (int, float)) else "It has no spending limit of its own.")
    return "The key works."
