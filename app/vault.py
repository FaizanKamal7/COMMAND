"""Secrets: an environment variable wins. If it is empty and SECRET_MANAGER_PROJECT is set, the value comes from
Google Secret Manager, read with the service account of the Google Cloud machine this runs on. Nothing is ever
written to disk or to the log."""
import base64
import logging
import os

import httpx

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
