"""The list of files to make smaller. Works like the list to convert, with a size in place of a format."""
from __future__ import annotations

import secrets
from pathlib import Path

from .core import Cancelled, ConversionError
from .engines import compress
from .engines.compress import nice
from .formats import FORMATS
from .jobs import File, Job, Store


class Compress(Store):
    @property
    def limit(self) -> float:
        """In bytes."""
        return (self.settings["limit"] if self.settings else 10) * 1e6

    def set_limit(self, megabytes: float) -> None:
        self.settings.change({"limit": megabytes})
        self._files_changed()

    @property
    def version(self) -> str:
        return f"{self.files_version}.{self.jobs_version}"

    def _describe(self, f: File) -> None:
        f.facts = compress.look(f.path, f.format)

    def _todo(self, f: File, limit: float) -> bool:
        job = next((j for j in self.jobs.values() if j.file is f), None)
        return bool(f.ready and not f.error and f.size > limit and compress.plan(f.facts, limit).fits
                    and not (job and job.limit == limit))

    def view(self) -> dict:
        limit, jobs = self.limit, {j.file.id: j for j in self.jobs.values()}
        out = []
        for f in self.files.values():
            row = {"id": f.id, "name": f.origin.name, "size": f.size, "ready": f.ready, "error": f.error,
                   "label": FORMATS[f.format].label if f.format else "", "todo": self._todo(f, limit), "state": "", "text": ""}
            if f.ready and not f.error:
                p = compress.plan(f.facts, limit)
                row["state"] = "small" if f.size <= limit else "go" if p.fits else "tight"
                row["text"] = f"Already under {nice(limit)}" if f.size <= limit else p.text
            if job := jobs.get(f.id):
                row["job"] = {"id": job.id, "status": job.status, "share": round(job.share, 2), "result": job.result,
                              "message": job.message, "size": job.size, "current": job.limit == limit,
                              "name": job.saved.name if job.saved else ""}
            out.append(row)
        return {"files": out, "limit": limit / 1e6}

    def begin(self) -> None:
        """Everything on the list that doesn't fit yet."""
        with self.lock:
            limit = self.limit
            new = []
            for f in self.files.values():
                if self._todo(f, limit):
                    jid = secrets.token_hex(6)
                    new.append(Job(jid, f, "", f.folder / f"job-{jid}", limit=limit))
            self._queue(new)

    def _convert(self, job: Job) -> None:
        def tell(share: float) -> None:
            if share - job.share >= 0.01 or share < job.share:
                job.share = share
                self._jobs_changed()
        f = job.file
        out, kind, job.result, job.message = compress.shrink(f.path, f.facts, job.limit, job.folder, tell)
        job.size = out.stat().st_size
        if not job.size:
            raise ConversionError("The result was an empty file.")
        if job.stop.is_set():
            raise Cancelled
        self._save(job, [out], FORMATS[kind].ext, f" (under {nice(job.limit)})", "compressed")
