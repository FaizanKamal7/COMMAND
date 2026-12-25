"""Start the app on this computer: python -m app"""
import json
import shutil
import socket
import threading
import time
import urllib.request
import webbrowser

from . import config


def ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
            return json.load(r).get("app") == "bot-control"
    except (OSError, ValueError, AttributeError):
        return False


def free(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return False
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def open_when_ready(port: int) -> None:
    for _ in range(60):
        if ours(port):
            webbrowser.open(f"http://localhost:{port}")
            return
        time.sleep(0.5)


def prepare_env() -> None:
    """Create .env from the example. If it exists, only add the settings that are new."""
    env, example = config.ROOT / ".env", config.ROOT / ".env.example"
    if not example.exists():
        return
    if not env.exists():
        shutil.copy(example, env)
        return
    text = env.read_text(encoding="utf-8-sig")
    known = {line.split("=", 1)[0].strip() for line in text.splitlines() if "=" in line}
    new = [line for line in example.read_text(encoding="utf-8").splitlines()
           if "=" in line and not line.startswith("#") and line.split("=", 1)[0] not in known]
    if new:
        with env.open("a", encoding="utf-8") as f:
            f.write(("" if text.endswith("\n") else "\n") + "\n".join(new) + "\n")


def main() -> None:
    prepare_env()
    port = None
    for candidate in range(8000, 8020):
        if ours(candidate):
            print(f"Bot Control is already running: http://localhost:{candidate}")
            webbrowser.open(f"http://localhost:{candidate}")
            return
        if port is None and free(candidate):
            port = candidate
            break
    if port is None:
        raise SystemExit("Ports 8000 to 8019 are all in use. Close another program and try again.")
    print(f"\n  Bot Control runs at http://localhost:{port}\n  Keep this window open. Closing it stops the bots.\n", flush=True)
    threading.Thread(target=open_when_ready, args=(port,), daemon=True).start()
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
