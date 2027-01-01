"""Keeps track of opened files and converts them in the background.

Each file is linked (or copied) into a work folder under a plain name. Programs
only ever see that, so the original can't be renamed, locked or written to.
"""
from __future__ import annotations

import logging
import os
import secrets
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import engines, thumbs
from .core import Cancelled, ConversionError, cancel_event, on_progress
from .detect import detect
from .formats import FORMATS, stem

log = logging.getLogger("converter")
SAVE_FOLDER = "Converted"
JUNK = {".ds_store", "thumbs.db", "desktop.ini"}
HELPER = {"spreadsheet": "LibreOffice", "slides": "LibreOffice", "document": "LibreOffice", "ebook": "Calibre"}


@dataclass
class File:
    id: str
    origin: Path
    folder: Path
    path: Path
    size: int = 0
    ready: bool = False
    format: str | None = None
    targets: dict = field(default_factory=dict)
    error: str = ""
    facts: object = None      # what Compress needs to know

    def pictured(self) -> bool:
        return self.ready and not self.error and thumbs.has(self.format)

    def view(self) -> dict:
        f = FORMATS.get(self.format or "")
        return {
            "id": self.id, "name": self.origin.name, "size": self.size, "error": self.error, "ready": self.ready,
            "format": self.format, "picture": self.pictured(), "label": f.label if f else "", "family": f.family if f else "",
            "targets": [{"id": t.id, "label": FORMATS[t.id].label, "lossless": t.lossless,
                         "note": t.note} for t, _ in self.targets.values()],
        }


@dataclass
class Job:
    id: str
    file: File
    target: str
    folder: Path
    status: str = "waiting"   # waiting, working, done, failed, stopped
    result: str = ""          # lossless, changed or lossy, once done
    message: str = ""
    saved: Path | None = None
    limit: float = 0          # for Compress: bytes allowed, how far along, bytes in the end
    share: float = 0
    cut: tuple = ()           # for Trim: start, end, as an exact copy
    size: int = 0
    parts: list = field(default_factory=list)   # for PDF: what goes in each, and the size before
    before: int = 0
    stop: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict:
        return {"id": self.id, "file": self.file.id, "target": self.target, "status": self.status,
                "result": self.result, "message": self.message, "name": self.saved.name if self.saved else "",
                "share": round(self.share, 2)}


def expand(paths) -> list[Path]:
    """Files as they are, folders as everything inside them."""
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            for root, folders, names in os.walk(p):
                # Results from last time aren't something to convert again.
                folders[:] = sorted(d for d in folders if d != SAVE_FOLDER and not d.startswith("."))
                out += [Path(root) / n for n in sorted(names) if n.lower() not in JUNK]
        else:
            out.append(p)
    return out


def free_name(folder: Path, base: str, ext: str) -> Path:
    """Claim a name nothing else has, by creating it."""
    n = 1
    while True:
        path = folder / f"{base}{f' ({n})' if n > 1 else ''}{ext}"
        try:
            if ext:
                path.touch(exist_ok=False)
            else:
                path.mkdir()
            return path
        except FileExistsError:
            n += 1


def move(src: Path, dst: Path) -> None:
    """Move onto a name already claimed, even on another drive."""
    try:
        os.replace(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


class Store:
    def __init__(self, root: Path, workers: int | None = None, settings=None, history=None):
        shutil.rmtree(root, ignore_errors=True)  # anything left after a crash
        root.mkdir(parents=True)
        self.root = root
        self.settings, self.history = settings, history
        self.files: dict[str, File] = {}
        self.jobs: dict[str, Job] = {}
        self.files_version = self.jobs_version = 1
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(workers or max(2, (os.cpu_count() or 2) // 2))
        self.readers = ThreadPoolExecutor(4)  # so new files show up during a long conversion

    def close(self) -> None:
        for job in list(self.jobs.values()):
            job.stop.set()
        self.readers.shutdown(wait=True, cancel_futures=True)
        self.pool.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(self.root, ignore_errors=True)

    def busy(self) -> bool:
        return any(j.status in ("waiting", "working") for j in list(self.jobs.values()))

    def _files_changed(self) -> None:
        with self.lock:
            self.files_version += 1

    def _jobs_changed(self) -> None:
        with self.lock:
            self.jobs_version += 1

    # files

    def add(self, paths) -> int:
        with self.lock:
            known = {f.origin for f in self.files.values()}
            new = []
            for p in dict.fromkeys(Path(os.path.abspath(p)) for p in expand(paths)):
                if p in known:
                    continue
                fid = secrets.token_hex(6)
                folder = self.root / fid
                f = File(fid, p, folder, folder / "source")
                self.files[fid] = f
                new.append(f)
            self.files_version += 1
        for f in new:
            self.readers.submit(self._read, f)
        return len(new)

    def _read(self, f: File) -> None:
        """Identify a file and list what it can become."""
        try:
            f.format = detect(f.origin, f.origin.name)
            f.size = f.origin.stat().st_size
            if f.format is None:
                f.error = "This type of file isn't supported yet." if f.size else "This file is empty."
            else:
                f.folder.mkdir()
                f.path = f.folder / f"source.{FORMATS[f.format].ext}"
                self._bring_in(f)
                self._describe(f)
        except ConversionError as e:
            f.error = str(e)
        except FileNotFoundError:
            f.error = "This file has been moved or deleted."
        except PermissionError:
            f.error = "This file couldn't be opened. Another program may be using it."
        except Exception:
            log.exception("could not read a file")
            f.error = "This file couldn't be read. It may be damaged."
        f.ready = True
        if f.id not in self.files:
            self._tidy(f)
        self._files_changed()

    def _describe(self, f: File) -> None:
        f.targets = engines.targets(f.path, f.format)
        if not f.targets:
            helper = HELPER.get(FORMATS[f.format].family)
            f.error = (f"Install {helper} to convert this, then open File Converter again." if helper
                       else f"There's nothing to convert {FORMATS[f.format].label} files to here.")

    @staticmethod
    def _bring_in(f: File) -> None:
        # A link costs nothing, even for a huge video. A read-only original is
        # copied instead, because tidying up a link would need its flag cleared.
        try:
            if not os.access(f.origin, os.W_OK):
                raise OSError
            os.link(f.origin, f.path)
        except OSError:
            f.path.unlink(missing_ok=True)
            shutil.copyfile(f.origin, f.path)

    def _tidy(self, f: File) -> None:
        shutil.rmtree(f.folder, ignore_errors=True)

    def remove(self, ids: list[str] | None = None) -> None:
        """Take files off the list. Their originals and results stay."""
        with self.lock:
            gone = [f for i in (list(self.files) if ids is None else ids) if (f := self.files.pop(i, None))]
            lost = {f.id for f in gone}
            jobs = [j for j in self.jobs.values() if j.file.id in lost]
            for j in jobs:
                del self.jobs[j.id]
                j.stop.set()
            self.files_version += 1
            self.jobs_version += 1
        working = {j.file.id for j in jobs if j.status == "working"}
        for f in gone:
            if f.ready and f.id not in working:
                self._tidy(f)  # otherwise whoever is using it tidies up

    def thumb(self, fid: str, side: int) -> bytes:
        """A small picture of a file, kept until the file is taken off the list."""
        f = self.files[fid]
        kept = f.folder / f"thumb-{side}"
        try:
            return kept.read_bytes()
        except FileNotFoundError:
            data = thumbs.picture(f.path, f.format, side)
        try:
            kept.write_bytes(data)
        except OSError:
            pass   # the file was just removed, or the disk is full
        return data

    # jobs

    def start(self, items: list[tuple[str, str]]) -> None:
        with self.lock:
            new = []
            for fid, target in items:
                f = self.files.get(fid)
                if f is None or target not in f.targets:
                    raise KeyError(target)
                jid = secrets.token_hex(6)
                new.append(Job(jid, f, target, f.folder / f"job-{jid}"))
            self._queue(new)

    def _queue(self, new: list[Job]) -> None:
        with self.lock:
            for job in new:
                # One result per file is shown, so an older attempt makes way.
                for old in [j for j in self.jobs.values() if j.file is job.file]:
                    old.stop.set()
                    del self.jobs[old.id]
                self.jobs[job.id] = job
            self.jobs_version += 1
        for job in new:
            self.pool.submit(self._work, job)

    def _work(self, job: Job) -> None:
        if job.stop.is_set():
            return
        job.status = "working"
        self._jobs_changed()
        token = cancel_event.set(job.stop)
        status = "done"
        try:
            job.folder.mkdir()
            self._convert(job)
        except Cancelled:
            status = "stopped"
        except ConversionError as e:
            status, job.message = "failed", str(e)
        except Exception as e:
            log.exception("conversion failed")
            status = "failed"
            job.message = ("The disk is full." if getattr(e, "errno", 0) == 28 or getattr(e, "winerror", 0) == 112
                           else "Something went wrong with this file. It may be damaged.")
        finally:
            cancel_event.reset(token)
        shutil.rmtree(job.folder, ignore_errors=True)
        job.status = status
        if job.file.id not in self.files:
            self._tidy(job.file)
        self._jobs_changed()

    def _convert(self, job: Job) -> None:
        f = job.file
        target, engine = f.targets[job.target]

        def tell(share: float) -> None:
            if share - job.share >= 0.01:
                job.share = share
                self._jobs_changed()
        token = on_progress.set(tell)
        try:
            outs = engine.convert(f.path, f.format, target.id, job.folder)
        finally:
            on_progress.reset(token)
        if job.share:
            tell(1)   # what's left is checking the result
        if not outs or not all(o.is_file() and o.stat().st_size for o in outs):
            raise ConversionError("The conversion produced an empty file.")
        if target.lossless:
            try:
                exact = engine.verify(f.path, f.format, target.id, outs)
            except Cancelled:
                raise
            except Exception:
                log.exception("lossless check failed to run")
                exact = False
            job.result = "lossless" if exact else "changed"
            job.message = target.note if exact else (
                "This didn't pass the lossless check, so some detail may differ. Keep your original.")
        else:
            job.result, job.message = "lossy", target.note
        if job.stop.is_set():
            raise Cancelled
        self._save(job, outs, FORMATS[target.id].ext)

    def _save(self, job: Job, outs: list[Path], ext: str, added: str = "", what: str = "converted",
              source: str = "") -> None:
        base = stem(job.file.origin.name) + added
        own = self.settings["convert_to"] if self.settings else ""
        folder = Path(own) if own else job.file.origin.parent / SAVE_FOLDER
        try:
            folder.mkdir(exist_ok=True, parents=bool(own))
            # A folder of its own when there are several, such as one per page.
            dest = free_name(folder, base, f".{ext}") if len(outs) == 1 else free_name(folder, base if added else f"{base} ({ext})", "")
        except OSError as e:
            raise ConversionError(f"Can't save in {folder}. The folder may be read-only.") from e
        try:
            if len(outs) == 1:
                move(outs[0], dest)
            else:
                digits = len(str(len(outs)))
                for n, o in enumerate(outs, 1):
                    move(o, dest / f"{stem(job.file.origin.name)}-{n:0{digits}}.{ext}")
        except OSError:
            shutil.rmtree(dest, ignore_errors=True) if dest.is_dir() else dest.unlink(missing_ok=True)
            raise
        job.saved = dest
        if self.history:
            self.history.add(what, dest, source or job.file.origin.name, job.result)


class Desk:
    """The pages that take files. New ones go to whichever is showing."""

    def __init__(self, **stores: Store):
        self.stores, self.page = stores, "convert"

    def turn(self, page: str) -> None:
        self.page = page if page in self.stores else "convert"

    def add(self, paths) -> None:
        self.stores[self.page].add(paths)

    def busy(self) -> bool:
        return any(s.busy() for s in self.stores.values())

    def close(self) -> None:
        for s in self.stores.values():
            s.close()
