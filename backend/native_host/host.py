#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen


# --------------------------------------------------
# Configuration
# --------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parents[1]
HOST = os.getenv("RANDOMIZESONGS_HOST", "127.0.0.1")
PORT = int(os.getenv("RANDOMIZESONGS_PORT", "8000"))
HEALTH_URL = f"http://{HOST}:{PORT}/"
LOG_FILE = BACKEND_DIR / "backend.log"


# --------------------------------------------------
# Native messaging stdio protocol
# --------------------------------------------------

def read_message() -> dict | None:
    raw_length = sys.stdin.buffer.read(4)
    if not raw_length or len(raw_length) < 4:
        return None
    message_length = struct.unpack("<I", raw_length)[0]
    raw_body = sys.stdin.buffer.read(message_length)
    return json.loads(raw_body.decode("utf-8"))


def send_message(payload: dict) -> None:
    encoded = json.dumps(payload).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


# --------------------------------------------------
# Backend launcher
# --------------------------------------------------

def is_backend_running(timeout: float = 0.8) -> bool:
    try:
        with urlopen(HEALTH_URL, timeout=timeout) as response:
            return response.status == 200
    except (URLError, TimeoutError, OSError):
        return False


def _resolve_backend_command() -> list[str] | None:
    venv_python = BACKEND_DIR / ".venv" / "bin" / "python"
    if venv_python.exists():
        return [
            str(venv_python),
            "-m",
            "uvicorn",
            "src.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
        ]

    uv_bin = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    if Path(uv_bin).exists():
        return [
            uv_bin,
            "run",
            "--project",
            str(BACKEND_DIR),
            "uvicorn",
            "src.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
        ]

    return None


def ensure_backend_running() -> dict:
    if is_backend_running():
        return {"ok": True, "already_running": True}

    command = _resolve_backend_command()
    if command is None:
        return {
            "ok": False,
            "error": "Could not find backend .venv or uv. Run `uv sync` in backend/ first.",
        }

    try:
        with LOG_FILE.open("ab") as log_handle:
            subprocess.Popen(
                command,
                cwd=str(BACKEND_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=log_handle,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        return {"ok": False, "error": f"Failed to start backend: {exc}"}

    # Wait up to 10 seconds for uvicorn to accept connections
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if is_backend_running():
            return {"ok": True, "started": True}
        time.sleep(0.25)

    return {
        "ok": False,
        "error": f"Backend did not start in time. Check {LOG_FILE}.",
    }


def main() -> None:
    message = read_message()
    if not message:
        return

    action = message.get("action")
    if action == "ensure_running":
        send_message(ensure_backend_running())
    elif action == "ping":
        send_message({"ok": True, "running": is_backend_running()})
    else:
        send_message({"ok": False, "error": f"Unknown action: {action}"})


if __name__ == "__main__":
    main()
