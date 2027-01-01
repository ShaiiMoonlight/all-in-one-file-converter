"""Shared pieces: targets, errors, and running outside programs."""
from __future__ import annotations

import contextvars
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class ConversionError(Exception):
    """Something the person can be told about, in plain words."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Target:
    id: str
    lossless: bool
    note: str = ""


# Converters never need the internet; this sends any attempt to a dead end.
OFFLINE = {k: "http://127.0.0.1:9" for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}

# Set while a job runs, so that cancelling a job can stop the program it started.
cancel_event: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar(
    "cancel_event", default=None
)

# Also set while a job runs: call it with how far along it is, from 0 to 1.
on_progress: contextvars.ContextVar = contextvars.ContextVar("on_progress", default=None)

WINDOWS = os.name == "nt"
# Everything the installer brings along sits next to the program.
_BASE = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent
BUNDLED = _BASE / "tools"
# These two install themselves without telling Windows where they are.
INSTALLED = {"soffice": "LibreOffice/program/soffice.com", "ebook-convert": "Calibre2/ebook-convert.exe"}


@lru_cache(maxsize=None)
def tool(name: str) -> str | None:
    """Full path of a program: ours first, then where it installs, then PATH."""
    if WINDOWS:
        places = [BUNDLED / f"{name}.exe", *BUNDLED.glob(f"*/{name}.exe")]
        if name in INSTALLED:
            places += [Path(root) / INSTALLED[name] for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")
                       if (root := os.environ.get(v))]
        for place in places:
            if place.is_file():
                return str(place)
        if name == "convert":
            return None  # Windows has an unrelated convert.exe, for disks
    return shutil.which(name)


def have(name: str) -> bool:
    return tool(name) is not None


def magick() -> str | None:
    """ImageMagick is `magick` from version 7 and `convert` before that."""
    return next((n for n in ("magick", "convert") if have(n)), None)


# Keeps black console windows from flashing up on Windows.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}


def _kill(proc: subprocess.Popen) -> None:
    """Stop a program and anything it started."""
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, **QUIET)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.wait()


def run(cmd: list, *, timeout: float | None = None, cwd: Path | None = None,
        env: dict | None = None, tick=None) -> bytes:
    """Run a program and return its output. Raises ConversionError on failure.
    `tick()` is called now and then while it works."""
    event = cancel_event.get()
    cmd = [tool(str(cmd[0])) or cmd[0], *cmd[1:]]
    name = Path(str(cmd[0])).stem
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            [str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=cwd,
            env={**os.environ, **OFFLINE, **(env or {})}, **QUIET,
        )
        deadline = time.monotonic() + timeout if timeout else None
        while True:
            try:
                proc.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if tick:
                    tick()
                if event and event.is_set():
                    _kill(proc)
                    raise Cancelled from None
                if deadline and time.monotonic() > deadline:
                    _kill(proc)
                    raise ConversionError(
                        f"{name} took too long and was stopped."
                    ) from None
        out.seek(0)
        if proc.returncode != 0:
            err.seek(0)
            lines = err.read().decode("utf-8", "replace").strip().splitlines()
            detail = lines[-1][:300] if lines else f"exit code {proc.returncode}"
            raise ConversionError(f"{name} couldn't convert this file: {detail}")
        return out.read()


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")
