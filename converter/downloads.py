"""Links people paste, and saving what is behind them."""
from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import engines, sites
from .core import Cancelled, ConversionError, _kill, cancel_event, run
from .detect import detect
from .engines.av import MUXER, probe
from .formats import FORMATS
from .jobs import free_name, move
from .prefs import SOUND, VIDEO, History, Settings, downloads_folder

log = logging.getLogger("converter")
AS_SENT = "Exactly as the site sent it"
ACTIVE = ("waiting", "working")


@dataclass
class Item:
    """One video. A playlist has many."""
    title: str
    seconds: float
    url: str
    number: int
    status: str = ""          # empty, waiting, working, done, failed, stopped
    share: float = 0
    speed: float = 0
    left: float = 0
    step: str = ""            # downloading or finishing
    result: str = ""
    message: str = ""
    saved: Path | None = None
    want: tuple = ()
    stop: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict:
        return {"title": self.title, "seconds": self.seconds, "status": self.status, "share": round(self.share, 3),
                "speed": self.speed, "left": self.left, "step": self.step, "result": self.result,
                "message": self.message, "name": self.saved.name if self.saved else ""}


@dataclass
class Link:
    id: str
    url: str
    status: str = "looking"   # looking, ready, failed
    error: str = ""
    info: dict = field(default_factory=dict)
    picture: str = ""
    items: list[Item] = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict:
        return {"id": self.id, "url": self.url, "status": self.status, "error": self.error, **self.info,
                "picture": bool(self.picture), "items": [i.view() for i in self.items]}


def links_in(text: str) -> list[str]:
    """Web addresses in what was pasted, whatever is around them."""
    found = []
    for word in re.split(r"[\s<>\"]+", text):
        word = word.strip("()[],;'")
        if not word:
            continue
        if "://" not in word and re.match(r"^[\w-]+(\.[\w-]+)+(/|$)", word):
            word = "https://" + word
        try:
            parts = urlsplit(word)
            if parts.scheme.lower() in ("http", "https") and parts.hostname:
                found.append(word)
        except ValueError:
            pass
    return list(dict.fromkeys(found))


def safe_name(title: str) -> str:
    """A title as a file name Windows accepts."""
    name = re.sub(r"\s+", " ", re.sub(r'[\x00-\x1f\x7f]', " ", title))
    name = name.translate(str.maketrans({":": "꞉", "/": "⁄", "\\": "⁄", "?": "？", "*": "＊", '"': "'",
                                         "<": "‹", ">": "›", "|": "-"}))
    name = name[:120].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "_" + name
    return name or "Video"


class Downloads:
    def __init__(self, home: Path, settings: Settings, history: History):
        self.root = home / "downloading"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self.cache = home / "sites-cache"
        self.settings, self.history = settings, history
        self.sites = sites.Sites(home)
        self.links: dict[str, Link] = {}
        self.version = 1
        self.lock = threading.RLock()
        self.lookers, self.pool = ThreadPoolExecutor(3), ThreadPoolExecutor(2)
        self.procs: set[subprocess.Popen] = set()

    def close(self) -> None:
        self.remove()
        self.lookers.shutdown(wait=True, cancel_futures=True)
        self.pool.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(self.root, ignore_errors=True)

    def busy(self) -> bool:
        return any(i.status in ACTIVE for link in list(self.links.values()) for i in link.items)

    def changed(self) -> None:
        with self.lock:
            self.version += 1

    # talking to websites

    def _talk(self, ask: dict, stop: threading.Event, hear=None) -> dict:
        """Run the fetching process to its end and return its last word."""
        ask = {**ask, "engine": self.sites.folder(), "cache": str(self.cache), "firefox": self.settings["firefox"]}
        proc = sites.start(ask)
        over = threading.Event()

        def watch():
            while not over.is_set():
                if stop.wait(0.2):
                    _kill(proc)
                    return
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        last: dict = {}
        try:
            for line in proc.stdout:
                try:
                    last = json.loads(line)
                except ValueError:
                    continue
                if hear and "share" in last:
                    hear(last)
            proc.wait()
        finally:
            over.set()
            watcher.join()
            proc.stdout.close()
        if stop.is_set():
            raise Cancelled
        if "error" in last:
            log.warning("a site said: %s", last.get("detail", last["error"]))
        elif not last or "share" in last:
            last = {"error": "The downloader stopped unexpectedly. Try again.", "stale": True}
        return last

    def _ask(self, ask: dict, stop: threading.Event, hear=None) -> dict:
        """Ask, and if the site seems to have changed, update and ask again."""
        answer = self._talk(ask, stop, hear)
        if answer.get("stale"):
            try:
                if self.sites.update():
                    answer = self._talk(ask, stop, hear)
            except Cancelled:
                raise
            except Exception:
                log.warning("could not update the downloader", exc_info=True)
        if "error" in answer:
            raise ConversionError(answer["error"])
        return answer

    # links

    def add(self, text: str) -> int:
        urls = links_in(text)
        if not urls:
            raise ConversionError("That doesn’t look like a link. Copy the address of the page with the video.")
        with self.lock:
            known = {link.url for link in self.links.values() if link.status != "failed"}
            for old in [k for k, link in self.links.items() if link.status == "failed" and link.url in urls]:
                del self.links[old]
            new = [Link(secrets.token_hex(6), u) for u in urls if u not in known]
            self.links = {**{link.id: link for link in new}, **self.links}  # newest on top
            self.version += 1
        for link in new:
            self.lookers.submit(self._look, link)
        if new and self.sites.due():
            threading.Thread(target=self._refresh, daemon=True).start()
        return len(new)

    def _refresh(self) -> None:
        try:
            self.sites.update()
        except Exception:
            log.warning("could not check for a newer downloader", exc_info=True)

    def _look(self, link: Link) -> None:
        try:
            if link.stop.is_set():
                return
            info = self._ask({"do": "look", "url": link.url}, link.stop)
            link.items = [Item(e["title"], e["seconds"], e["url"] or link.url, 0 if e["url"] else e["number"])
                          for e in info["entries"]]
            link.picture = info["picture"]
            link.info = {k: info[k] for k in ("title", "site", "by", "heights", "silent", "soundOnly")}
            link.status = "ready"
        except Cancelled:
            return
        except ConversionError as e:
            link.status, link.error = "failed", str(e)
        except Exception:
            log.exception("could not look at a link")
            link.status, link.error = "failed", "Something went wrong. Try again."
        self.changed()

    def remove(self, ids: list[str] | None = None) -> None:
        with self.lock:
            for i in list(self.links) if ids is None else ids:
                if link := self.links.pop(i, None):
                    link.stop.set()
                    for item in link.items:
                        item.stop.set()
            self.version += 1

    def tidy(self) -> None:
        """Take finished and failed links off the list."""
        self.remove([k for k, link in self.links.items() if link.status == "failed" or link.items and all(
            i.status == "done" for i in link.items)])

    # saving

    def start(self, link_id: str, numbers: list[int], kind: str, fmt: str, quality: int) -> None:
        if fmt not in {"video": VIDEO, "sound": SOUND}[kind] or type(quality) is not int or not 0 <= quality < 20000:
            raise ValueError(fmt)
        with self.lock:
            link = self.links[link_id]
            chosen = [link.items[n] for n in numbers]
            new = [i for i in chosen if i.status not in ACTIVE]
            for item in new:
                item.want, item.stop = (kind, fmt, quality), threading.Event()
                item.status, item.message, item.result, item.saved = "waiting", "", "", None
                item.share = item.speed = item.left = 0
            self.version += 1
        for item in new:
            self.pool.submit(self._work, link, item, item.stop)

    def stop(self, link_id: str, numbers: list[int] | None = None) -> None:
        with self.lock:
            link = self.links[link_id]
            for item in link.items if numbers is None else [link.items[n] for n in numbers]:
                if item.status in ACTIVE:
                    item.stop.set()
                    if item.status == "waiting":
                        item.status = "stopped"
            self.version += 1

    def _work(self, link: Link, item: Item, stop: threading.Event) -> None:
        if stop.is_set() or item.stop is not stop:
            return
        item.status, item.step = "working", "downloading"
        self.changed()
        folder = self.root / secrets.token_hex(6)
        token, status = cancel_event.set(stop), "done"
        try:
            folder.mkdir()
            self._save(link, item, folder)
        except Cancelled:
            status = "stopped"
        except ConversionError as e:
            status, item.message = "failed", str(e)
        except Exception as e:
            log.exception("download failed")
            full = getattr(e, "errno", 0) == 28 or getattr(e, "winerror", 0) == 112
            status, item.message = "failed", "The disk is full." if full else "Something went wrong. Try again."
        finally:
            cancel_event.reset(token)
        shutil.rmtree(folder, ignore_errors=True)
        item.status = status
        self.changed()

    def _save(self, link: Link, item: Item, folder: Path) -> None:
        kind, fmt, quality = item.want

        def hear(news):
            item.share, item.speed, item.left = news["share"], news["speed"], news["left"]
            self.changed()
        answer = self._ask({"do": "get", "url": item.url, "number": item.number, "kind": kind, "format": fmt,
                            "quality": quality, "folder": str(folder)}, item.stop, hear)
        item.step, item.share = "finishing", 1
        self.changed()
        got = Path(answer["file"])
        have = detect(got, got.name)
        if have is None:
            raise ConversionError("The site sent something that isn’t a video or sound.")
        if kind == "sound" and FORMATS[have].family == "video":
            got, have = self._sound_of(got, folder)
        out, item.result, item.message = got, "lossless", AS_SENT
        if fmt not in ("original", have):
            out, item.result, item.message = self._change(got, have, fmt, folder)
        if item.stop.is_set():
            raise Cancelled
        ext = f".{FORMATS[have if fmt == 'original' else fmt].ext}"
        home = Path(self.settings["download_to"] or downloads_folder())
        try:
            home.mkdir(parents=True, exist_ok=True)
            dest = free_name(home, safe_name(item.title), ext)
        except OSError as e:
            raise ConversionError(f"Can’t save in {home}. Choose another folder in Settings.") from e
        try:
            move(out, dest)
        except OSError:
            dest.unlink(missing_ok=True)
            raise
        item.saved = dest
        self.history.add("downloaded", dest, link.info.get("site") or urlsplit(link.url).hostname or "", item.result)

    @staticmethod
    def _sound_of(got: Path, folder: Path) -> tuple[Path, str]:
        """Lift the sound out untouched, for sites that only send it with the picture."""
        sound = probe(got).audio
        if not sound:
            raise ConversionError("This video has no sound.")
        have = {"aac": "m4a", "alac": "m4a", "mp3": "mp3", "opus": "opus", "vorbis": "ogg"}.get(sound[0]["codec_name"], "mka")
        out = folder / f"sound.{have}"
        run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", got, "-map", "0:a:0", "-c", "copy", "-map_metadata", "0",
             *(["-f", MUXER[have]] if have in MUXER else []), out])
        return out, have

    @staticmethod
    def _change(got: Path, have: str, fmt: str, folder: Path) -> tuple[Path, str, str]:
        """Into the format asked for, by the same engine and rules as any other file."""
        can = engines.targets(got, have)
        if fmt not in can:
            raise ConversionError(f"This one can’t be saved as {FORMATS[fmt].label}. Try another format.")
        target, engine = can[fmt]
        (folder / "out").mkdir()
        out = engine.convert(got, have, fmt, folder / "out")[0]
        if target.lossless and engine.verify(got, have, fmt, [out]):
            return out, "lossless", target.note
        return out, "lossy", target.note if not target.lossless else "This didn’t pass the check for an exact copy"
