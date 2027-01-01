"""The list of files to trim. Each one is cut by itself."""
from __future__ import annotations

import secrets
import threading

from .core import Cancelled, ConversionError
from .engines import trim
from .formats import FORMATS
from .jobs import File, Job, Store


class Trim(Store):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.strips: dict[str, list[str]] = {}
        self.drawing = threading.Lock()   # one timeline at a time

    @property
    def version(self) -> str:
        return f"{self.files_version}.{self.jobs_version}"

    def _describe(self, f: File) -> None:
        f.facts = trim.look(f.path, f.format)

    def view(self) -> list[dict]:
        jobs, out = {j.file.id: j for j in self.jobs.values()}, []
        for f in self.files.values():
            row = {"id": f.id, "name": f.origin.name, "size": f.size, "ready": f.ready, "error": f.error}
            if f.ready and not f.error:
                row |= {"seconds": f.facts.seconds, "video": f.facts.video}
            if job := jobs.get(f.id):
                row["job"] = {"id": job.id, "status": job.status, "share": round(job.share, 2), "result": job.result,
                              "message": job.message, "cut": job.cut, "name": job.saved.name if job.saved else ""}
            out.append(row)
        return out

    def find(self, fid: str) -> File:
        f = self.files[fid]
        if not f.facts:
            raise KeyError(fid)
        return f

    def strip(self, fid: str) -> list[str]:
        f = self.find(fid)
        with self.drawing:
            if fid not in self.strips and fid in self.files:
                self.strips[fid] = trim.strip(f.path, f.facts)
            return self.strips.get(fid, [])

    def remove(self, ids=None) -> None:
        super().remove(ids)
        self.strips = {k: v for k, v in self.strips.items() if k in self.files}

    def begin(self, fid: str, start: float, end: float, exact: bool) -> None:
        f, jid = self.find(fid), secrets.token_hex(6)
        cut = (round(float(start), 3), round(float(end), 3), bool(exact))
        if not 0 <= cut[0] < cut[1]:
            raise ConversionError("The end has to come after the start.")
        self._queue([Job(jid, f, "", f.folder / f"job-{jid}", cut=cut)])

    def _convert(self, job: Job) -> None:
        def tell(share: float) -> None:
            if share - job.share >= 0.01 or share < job.share:
                job.share = share
                self._jobs_changed()
        f = job.file
        out, kind, job.result, job.message = trim.cut(f.path, f.format, f.facts, *job.cut, job.folder, tell)
        if not out.stat().st_size:
            raise ConversionError("The result was an empty file.")
        if job.stop.is_set():
            raise Cancelled
        self._save(job, [out], FORMATS[kind].ext, " (trimmed)", "trimmed")
