"""Settings and history: two small files in the program's own folder."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from .formats import FORMATS

log = logging.getLogger("converter")
VERSION = "1.6.0"
VIDEO = ("mp4", "mkv", "webm", "mov")
SOUND = ("original", "mp3", "m4a", "wav", "flac")
QUALITY = (0, 2160, 1440, 1080, 720, 480, 360)   # 0 is the best there is
KEEP = 500


def write(path: Path, data) -> None:
    """All or nothing, so a crash can't leave half a file."""
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(part, path)


def read(path: Path, kind: type):
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, kind) else kind()
    except FileNotFoundError:
        return kind()
    except (OSError, ValueError):
        log.exception("could not read %s", path.name)
        return kind()


def downloads_folder() -> Path:
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                value = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Downloads"


def _folder(value) -> bool:
    return isinstance(value, str) and (not value or Path(value).is_absolute())


def _prefer(value) -> bool:
    return isinstance(value, dict) and all(
        t == "" or (t in FORMATS and FORMATS[t].family == family) for family, t in value.items())


# name -> (what it starts as, what it may be)
SETTINGS = {
    "theme": ("system", ("system", "light", "dark").__contains__),
    "glass": (True, lambda v: isinstance(v, bool)),
    "view": ("auto", ("auto", "pictures", "list").__contains__),
    "convert_to": ("", _folder),             # empty: a "Converted" folder beside each original
    "download_to": ("", _folder),            # empty: the Downloads folder
    "prefer": ({}, _prefer),                 # family -> format to pick first, when it is exact
    "kind": ("video", ("video", "sound").__contains__),
    "video": ("mp4", VIDEO.__contains__),
    "sound": ("original", SOUND.__contains__),
    "quality": (0, QUALITY.__contains__),
    "firefox": (False, lambda v: isinstance(v, bool)),
    "limit": (10, lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0.1 <= v <= 100_000),   # megabytes
    "history": (True, lambda v: isinstance(v, bool)),
    "updates": (True, lambda v: isinstance(v, bool)),
}


class Settings:
    def __init__(self, home: Path):
        self.path = home / "settings.json"
        saved = read(self.path, dict)
        self.values = {}
        for name, (start, allowed) in SETTINGS.items():
            value = saved.get(name, start)
            self.values[name] = value if self._fits(allowed, value) else start

    @staticmethod
    def _fits(allowed, value) -> bool:
        try:
            return bool(allowed(value))
        except TypeError:
            return False

    def __getitem__(self, name: str):
        return self.values[name]

    def change(self, changes: dict) -> None:
        for name, value in changes.items():
            if not self._fits(SETTINGS[name][1], value):
                raise ValueError(name)
        self.values |= changes
        write(self.path, self.values)

    def view(self) -> dict:
        return {**self.values, "downloads_folder": str(downloads_folder())}


class History:
    """The latest results, newest first."""

    def __init__(self, home: Path, settings: Settings):
        self.path, self.settings = home / "history.json", settings
        self.items: list[dict] = [i for i in read(self.path, list) if isinstance(i, dict) and "path" in i]
        self.version = 1
        self.lock = threading.Lock()

    def add(self, what: str, saved: Path, source: str, result: str) -> None:
        """`what` is converted, compressed, trimmed, downloaded, or for PDFs joined, split, edited or shrunk; `source` is a file name or a website."""
        if not self.settings["history"]:
            return
        with self.lock:
            n = max((i.get("id", 0) for i in self.items), default=0) + 1
            self.items.insert(0, {"id": n, "when": int(time.time()), "what": what, "path": str(saved),
                                  "source": source, "result": result})
            del self.items[KEEP:]
            self._save()

    def clear(self) -> None:
        with self.lock:
            self.items = []
            self._save()

    def find(self, n: int) -> Path:
        return Path(next(i["path"] for i in self.items if i.get("id") == n))

    def _save(self) -> None:
        self.version += 1
        try:
            write(self.path, self.items)
        except OSError:  # a full disk shouldn't turn a finished job into a failed one
            log.exception("could not save the history")

    def view(self) -> list[dict]:
        return [{**i, "name": Path(i["path"]).name, "folder": str(Path(i["path"]).parent)} for i in self.items]
