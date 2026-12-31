"""New versions of the app itself, from its Releases page on GitHub."""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .core import WINDOWS, ConversionError
from .prefs import VERSION

log = logging.getLogger("converter")
REPO = "ShaiiMoonlight/all-in-one-file-converter"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
FILES = f"https://github.com/{REPO}/releases/download/"
SETUP = "File.Converter.Setup.exe"
DAY = 20 * 3600
PAUSE = 2


def number(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


class Updates:
    def __init__(self, home: Path):
        self.home = home / "update"
        shutil.rmtree(self.home, ignore_errors=True)   # the installer that made this version
        self.checked = home / "update-checked"
        self.state, self.version, self.share = "", "", 0.0   # state: empty, available, downloading, installing
        self.offer: dict = {}
        self.changes = 1
        self.lock = threading.Lock()

    def view(self) -> dict:
        return {"state": self.state, "version": self.version, "share": round(self.share, 2)}

    def _now(self, state: str, share: float = 0) -> None:
        self.state, self.share = state, share
        self.changes += 1

    def wait(self) -> None:
        """Not now after all: leave the new version on offer."""
        self._now("available")

    def due(self) -> bool:
        try:
            return not 0 <= time.time() - self.checked.stat().st_mtime < DAY
        except OSError:
            return True

    def check(self) -> bool:
        """Look for a newer version. True if there is one."""
        with self.lock:
            if self.state in ("downloading", "installing"):
                return True
            try:
                with urllib.request.urlopen(LATEST, timeout=20) as r:
                    latest = json.load(r)
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                latest = {}   # nothing has been published yet
            version = str(latest.get("tag_name", "")).removeprefix("v")
            asset = next((a for a in latest.get("assets", []) if a["name"] == SETUP), None)
            if not asset or number(version) <= number(VERSION):
                self.checked.touch()   # an update that is waiting is offered again at the next start
                self._now("")
                return False
            self.offer, self.version = asset, version
            self._now("available")
            return True

    def quietly(self) -> None:
        """At the start of the program, when no one is waiting for an answer."""
        try:
            self.check()
        except Exception:
            log.warning("could not look for a new version", exc_info=True)

    def fetch(self) -> Path:
        """Download the installer, and only accept the very file that was published."""
        with self.lock:
            if self.state != "available":
                raise ConversionError("There’s no new version to install.")
            self._now("downloading")
        try:
            digest = str(self.offer.get("digest") or "")
            if not self.offer["browser_download_url"].startswith(FILES) or not digest.startswith("sha256:"):
                raise ValueError("not a file we can check")
            shutil.rmtree(self.home, ignore_errors=True)
            self.home.mkdir(exist_ok=True)
            setup = self.home / SETUP
            self._download(self.offer["browser_download_url"], setup, self.offer["size"])
            with open(setup, "rb") as f:
                seen = hashlib.file_digest(f, "sha256").hexdigest()
            if "sha256:" + seen != digest:
                raise ValueError("the installer doesn't match the published one")
        except Exception as e:
            log.warning("could not fetch the new version", exc_info=True)
            shutil.rmtree(self.home, ignore_errors=True)
            self._now("available")
            full = getattr(e, "errno", 0) == 28 or getattr(e, "winerror", 0) == 112
            raise ConversionError("The disk is full." if full else
                                  "The new version couldn’t be downloaded. Nothing was changed. Try again later.") from e
        return setup

    def _download(self, url: str, to: Path, size: int) -> None:
        """It's a big file, so carry on where it stopped when the connection drops."""
        done, failed = 0, 0
        with open(to, "wb") as f:
            while done < size:
                start = done
                try:
                    ask = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
                    with urllib.request.urlopen(ask, timeout=60) as r:
                        if done and r.status != 206:   # it only sends the whole file
                            f.seek(0)
                            f.truncate()
                            start = done = 0
                        while done < size and (block := r.read1(1 << 20)):
                            f.write(block)
                            done += len(block)
                            self._now("downloading", done / size)
                    if done < size:
                        raise ConnectionError("the connection closed early")
                except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError):
                    failed = 1 if done > start else failed + 1   # only give up when it stops getting anywhere
                    if failed > 4:
                        raise
                    log.warning("the download stopped at %d of %d", done, size)
                    time.sleep(PAUSE * failed)

    def install(self, setup: Path, close) -> None:
        """Hand over to the installer. It waits for this program to close, then opens the new one."""
        self._now("installing", 1)
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        try:
            subprocess.Popen([str(setup), "/S", "/UPDATE"], creationflags=flags, close_fds=True, cwd=setup.parent.parent,
                             env=os.environ | {"PYINSTALLER_RESET_ENVIRONMENT": "1"})
        except OSError as e:
            self.wait()
            raise ConversionError("Windows didn’t let the new version start. Nothing was changed.") from e
        late = threading.Timer(90, self.wait)   # still open? The installer has given up by now
        late.daemon = True
        late.start()
        close()
