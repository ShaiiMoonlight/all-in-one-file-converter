"""Decides whether to open a window or hand files to the one already open.

Only light imports here: Explorer starts the program once per selected file.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "File Converter"


class OnlyOne:
    """Held by the first copy running. Windows lets go of it even after a crash."""

    def __init__(self, home: Path = HOME):
        home.mkdir(parents=True, exist_ok=True)
        self.note = home / "running.json"
        self._file = open(home / "running.lock", "a+b")
        self.first = self._lock()
        if self.first:
            self.note.unlink(missing_ok=True)

    def _lock(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt
                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def announce(self, port: int, key: str) -> None:
        part = self.note.with_suffix(".part")
        part.write_text(json.dumps({"port": port, "key": key}), "utf-8")
        os.replace(part, self.note)

    def hand_over(self, paths: list[str], patience: float = 30) -> bool:
        """Give files to the first copy, which may still be starting up."""
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        end = time.monotonic() + patience
        while time.monotonic() < end:
            try:
                there = json.loads(self.note.read_text("utf-8"))
                request = urllib.request.Request(
                    f"http://127.0.0.1:{there['port']}/api/open", json.dumps({"paths": paths}).encode(),
                    {"X-Key": there["key"]})
                direct.open(request, timeout=10).close()
                return True
            except (OSError, ValueError, KeyError):
                time.sleep(0.2)
        return False


def main(args: list[str]) -> None:
    if args[:1] == ["--selftest"]:
        from .window import selftest
        return selftest(Path(args[1]))
    paths = [os.path.abspath(a) for a in args]
    one = OnlyOne()
    if not one.first:
        sys.exit(0 if one.hand_over(paths) else 1)
    from .window import run
    run(one, paths)
