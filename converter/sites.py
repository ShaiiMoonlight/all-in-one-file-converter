"""Which copy of yt-dlp to use, and fetching a newer one.

Websites change every few weeks. The app comes with a copy that works on the day it
is built, and keeps newer ones in the program's own folder.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .core import _BASE, QUIET

log = logging.getLogger("converter")
INDEX = "https://pypi.org/pypi"
BUILT_IN = _BASE / "engine"
DAY = 20 * 3600


def command(ask: dict) -> list[str]:
    me = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "converter"]
    return [*me, "--fetch", json.dumps(ask)]


def start(ask: dict) -> subprocess.Popen:
    return subprocess.Popen(command(ask), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            cwd=Path(__file__).resolve().parents[1], **QUIET)


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


class Sites:
    def __init__(self, home: Path):
        self.home = home / "engine"
        self.home.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.version = ""

    def folder(self) -> str:
        """The newest copy. Empty means the one Python already knows."""
        found = {p.name: p for p in self.home.iterdir() if p.is_dir() and re.fullmatch(r"[\d.]+", p.name)}
        if BUILT_IN.is_dir():
            built_in = (BUILT_IN / "version.txt").read_text("utf-8").strip()
            found.setdefault(built_in, BUILT_IN)
        return str(found[max(found, key=_number)]) if found else ""

    def _ask_version(self, folder: str) -> str:
        proc = start({"do": "version", "engine": folder})
        try:
            out, _ = proc.communicate(timeout=90)
            return json.loads(out.splitlines()[-1]).get("version", "")
        except (subprocess.TimeoutExpired, ValueError, IndexError):
            proc.kill()
            return ""

    def current(self) -> str:
        if not self.version:
            self.version = self._ask_version(self.folder())
        return self.version

    def due(self) -> bool:
        try:
            return time.time() - (self.home / "checked").stat().st_mtime > DAY
        except OSError:
            return True

    def update(self) -> bool:
        """Get a newer copy if there is one. True if something changed."""
        with self.lock:
            have = self.current()
            info = self._json("yt-dlp")
            (self.home / "checked").touch()
            new = info["info"]["version"]
            if _number(new) <= _number(have):
                return False
            fresh = self.home / "fresh"
            shutil.rmtree(fresh, ignore_errors=True)
            fresh.mkdir()
            try:
                self._unpack(info, fresh)
                # Its helper for YouTube has to be the version it asks for.
                for need in info["info"]["requires_dist"] or []:
                    if m := re.match(r"yt-dlp-ejs==([\w.]+)\s*;.*extra == .default", need):
                        self._unpack(self._json("yt-dlp-ejs", m[1]), fresh)
                if self._ask_version(str(fresh)) != new:
                    raise ValueError("the new version doesn't start")
                fresh.rename(self.home / new)
            finally:
                shutil.rmtree(fresh, ignore_errors=True)
            self.version = new
            for old in self.home.iterdir():
                if old.is_dir() and old.name != new:
                    shutil.rmtree(old, ignore_errors=True)  # one still in use stays until next time
            log.warning("downloader updated from %s to %s", have, new)
            return True

    @staticmethod
    def _json(name: str, version: str = "") -> dict:
        with urllib.request.urlopen("/".join(filter(None, (INDEX, name, version, "json"))), timeout=20) as r:
            return json.load(r)

    @staticmethod
    def _unpack(info: dict, folder: Path) -> None:
        wheel = next(u for u in info["urls"] if u["filename"].endswith("-py3-none-any.whl"))
        with urllib.request.urlopen(wheel["url"], timeout=60) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
            raise ValueError("the download was damaged")
        zipfile.ZipFile(io.BytesIO(data)).extractall(folder)
