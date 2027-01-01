"""The PDFs being worked on. The page keeps track of the order; this saves it."""
from __future__ import annotations

import secrets

from .core import Cancelled, ConversionError
from .engines import pdf
from .jobs import File, Job, Store


class Pdf(Store):
    @property
    def version(self) -> str:
        return f"{self.files_version}.{self.jobs_version}"

    def _describe(self, f: File) -> None:
        f.facts = pdf.look(f.path, f.format)

    def view(self) -> dict:
        files = [{"id": f.id, "name": f.origin.name, "size": f.size, "ready": f.ready, "error": f.error,
                  "pages": f.facts.pages if f.facts else 0, "signed": bool(f.facts and f.facts.signed)} for f in self.files.values()]
        job = next(iter(self.jobs.values()), None)
        return {"files": files, "job": job and {
            "id": job.id, "status": job.status, "share": round(job.share, 2), "result": job.result, "message": job.message,
            "count": len(job.parts), "size": job.size, "before": job.before, "name": job.saved.name if job.saved else ""}}

    def find(self, fid: str) -> File:
        f = self.files[fid]
        if not f.facts:
            raise KeyError(fid)
        return f

    def begin(self, parts: list, pictures: str) -> None:
        """`parts` are the PDFs to make, each a list of [file, page number, quarter turns]."""
        if pictures not in pdf.PICTURES:
            raise ValueError(pictures)
        with self.lock:
            if self.busy():
                raise ConversionError("The last one is still being saved.")
            plan = [[(self.find(fid), int(n), int(turn) % 4) for fid, n, turn in part] for part in parts]
            pages = [(f.id, n) for part in plan for f, n, _ in part]
            if not plan or not all(plan) or len(set(pages)) < len(pages) or any(not 0 <= n < self.files[i].facts.pages for i, n in pages):
                raise ValueError("pages")
            self.jobs.clear()   # only the latest result is shown
            jid, first = secrets.token_hex(6), plan[0][0][0]
            used = {f.id: f for part in plan for f, _, _ in part}
            self._queue([Job(jid, first, pictures, first.folder / f"job-{jid}", parts=plan, before=sum(f.size for f in used.values()))])

    def remove(self, ids=None) -> None:
        with self.lock:   # taking away a file that is being read stops the saving
            for job in self.jobs.values():
                if ids is None or any(f.id in ids for part in job.parts for f, _, _ in part):
                    job.stop.set()
        super().remove(ids)

    def _convert(self, job: Job) -> None:
        def tell(share: float) -> None:
            if share - job.share >= 0.01:
                job.share = share
                self._jobs_changed()
        files = {f.id: f for part in job.parts for f, _, _ in part}
        one = len(files) == 1 and len(job.parts) == 1
        whole = one and [(n, turn) for _, n, turn in job.parts[0]] == [(n, 0) for n in range(job.file.facts.pages)]
        outs, job.result = pdf.save([[(f.path, n, turn) for f, n, turn in part] for part in job.parts],
                                    {str(f.path): f.origin.stem for f in files.values()}, job.target, job.folder, tell)
        job.size = sum(o.stat().st_size for o in outs)
        if whole and job.size > job.before * 0.98:
            raise ConversionError("Nothing was saved, because this PDF can’t get any smaller without losing something." if job.target == "exact"
                                  else "Nothing was saved, because this PDF is already as small as it gets.")
        job.message = ("This didn’t pass the check. Keep your original" if job.result == "changed"
                       else "Every page is exact" if job.result == "lossless" else "Pictures lost some detail")
        if job.stop.is_set():
            raise Cancelled
        what = "shrunk" if whole else "split" if len(outs) > 1 else "edited" if one else "joined"
        others = len(files) - 1
        self._save(job, outs, "pdf", " (smaller)" if whole else f" ({what})", what,
                   job.file.origin.name + (f" and {others} more" if others else ""))
