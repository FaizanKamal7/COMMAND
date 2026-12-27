"""Secrets: an environment variable wins. If it is empty and SECRET_MANAGER_PROJECT is set, the value comes from
Google Secret Manager, read with the service account of the Google Cloud machine this runs on. Nothing is ever
written to the log.

Keys you type on the Settings page are stored by keys.py, encrypted with seal() below. The master key for that comes from
KEYS_MASTER_KEY, through secret(), so it is never in the data folder: a copy of the data folder alone cannot be opened."""
import base64
import logging
import os

import httpx
from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger("vault")
METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
_token: str | None = None


def _access_token() -> str:
    global _token
    if _token is None:
        res = httpx.get(METADATA, headers={"Metadata-Flavor": "Google"}, timeout=3)
        res.raise_for_status()
        _token = res.json()["access_token"]
    return _token


def secret(name: str) -> str:
    """The value of an environment variable, or of the Secret Manager secret with the same name."""
    value = os.getenv(name, "")
    project = os.getenv("SECRET_MANAGER_PROJECT", "").strip()
    if value or not project:
        return value
    url = f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{name}/versions/latest:access"
    try:
        res = httpx.get(url, headers={"Authorization": f"Bearer {_access_token()}"}, timeout=5)
        if res.status_code == 404:
            return ""
        res.raise_for_status()
        return base64.b64decode(res.json()["payload"]["data"]).decode().strip()
    except (httpx.HTTPError, KeyError, ValueError) as err:
        log.warning("Secret %s could not be read from Secret Manager: %s", name, type(err).__name__)
        return ""


# ---- encryption of the keys typed in the portal ----
MASTER = "KEYS_MASTER_KEY"


def _box() -> Fernet:
    master = secret(MASTER).strip()
    if not master:
        raise ValueError(f"{MASTER} is not set.")
    try:
        return Fernet(master)
    except ValueError as err:
        raise ValueError(f"{MASTER} is not a valid master key. It must be 44 characters made by Fernet.") from err


def new_master() -> str:
    return Fernet.generate_key().decode()


def seal(value: str) -> str:
    return _box().encrypt(value.encode()).decode()


def unseal(token: str) -> str:
    """Raises ValueError if the master key is missing or is not the one the value was sealed with."""
    try:
        return _box().decrypt(token.encode()).decode()
    except InvalidToken as err:
        raise ValueError(f"The stored key was made with another {MASTER}.") from err
