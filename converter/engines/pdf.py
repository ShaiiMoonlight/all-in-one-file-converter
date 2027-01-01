"""Joins, splits, reorders, turns and shrinks PDFs.

Pages are moved whole, never redrawn, and each one is compared with its original
afterwards. Only shrinking touches anything on a page, and then only its pictures.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from ..core import ConversionError, run

# How sharp pictures stay: dots per inch, JPEG quality. Typed text is never touched.
PICTURES = {"exact": None, "smaller": (150, 75), "smallest": (100, 55)}
drawing = threading.Lock()   # the PDF library does one thing at a time


@dataclass
class Facts:
    pages: int
    signed: bool


def _open(path: Path) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as e:   # the library raises many kinds on damaged files
        raise ConversionError("This PDF is damaged and couldn’t be opened.") from e
    if doc.needs_pass:
        doc.close()
        raise ConversionError("This PDF has a password. Save a copy without one first.")
    return doc


def look(path: Path, fmt: str) -> Facts:
    if fmt != "pdf":
        raise ConversionError("Only PDFs go here. Convert can turn many other files into PDFs.")
    with drawing, _open(path) as doc:
        if not len(doc):
            raise ConversionError("This PDF has no pages.")
        return Facts(len(doc), doc.get_sigflags() > 0)


def picture(path: Path, n: int, side: int) -> bytes:
    """One page as a JPEG, `side` dots along its longer side."""
    with drawing, _open(path) as doc:
        page = doc[n]
        zoom = side / max(page.rect.width, page.rect.height, 1)
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("jpeg", jpg_quality=85)


def save(parts: list, names: dict[str, str], pictures: str, outdir: Path, tell=lambda share: None) -> tuple[list[Path], str]:
    """Each part becomes a PDF; it's a list of (file, page number, quarter turns).
    `names` is what to call each file in the bookmarks. Returns the files and whether they are lossless, changed or lossy.

    The work happens in a process of its own, so that it can be stopped and can't hold up the window."""
    ask, answer, along = outdir / "ask.json", outdir / "answer.json", outdir / "along.txt"
    ask.write_text(json.dumps({"parts": [[[str(p), n, turn] for p, n, turn in part] for part in parts],
                               "names": names, "pictures": pictures, "folder": str(outdir)}), "utf-8")

    def tick() -> None:
        try:
            tell(float(along.read_text() or 0))
        except (OSError, ValueError):
            pass
    me = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "converter"]
    run([*me, "--pdf-save", ask], cwd=Path(__file__).resolve().parents[2], tick=tick)
    said = json.loads(answer.read_text("utf-8")) if answer.exists() else {"error": "These PDFs couldn’t be saved."}
    if "error" in said:
        raise ConversionError(said["error"])
    return [Path(p) for p in said["files"]], said["result"]


# --- in the other process ----------------------------------------------------

def main(path: str) -> None:
    ask = json.loads(Path(path).read_text("utf-8"))
    folder, results, outs = Path(ask["folder"]), [], []
    total, done = sum(map(len, ask["parts"])) or 1, 0
    try:
        for number, part in enumerate(ask["parts"], 1):
            out = folder / f"out-{number}.pdf"
            _build(part, ask["names"], PICTURES[ask["pictures"]], out)

            def along(n: int) -> None:
                if n % 10 == 0:
                    (folder / "along.txt").write_text(f"{(done + n) / total:.3f}")
            same = _same(part, out, along)
            done += len(part)
            results.append("lossless" if same else "changed" if ask["pictures"] == "exact" else "lossy")
            outs.append(str(out))
        said = {"files": outs, "result": next((r for r in ("changed", "lossy") if r in results), "lossless")}
    except ConversionError as e:
        said = {"error": str(e)}
    except MemoryError:
        said = {"error": "These PDFs are too big for this computer’s memory."}
    except OSError as e:
        said = {"error": "The disk is full." if e.errno == 28 or getattr(e, "winerror", 0) == 112 else "These PDFs couldn’t be saved."}
    except Exception as e:
        print(repr(e), file=sys.stderr)
        said = {"error": "These PDFs couldn’t be saved. One of them may be damaged."}
    (folder / "answer.json").write_text(json.dumps(said), "utf-8")


def _build(part: list, names: dict[str, str], squeeze: tuple | None, out: Path) -> None:
    files = list(dict.fromkeys(p for p, _, _ in part))
    marks = []
    if len(files) == 1:
        # Picking pages from the document itself keeps everything else about it.
        doc = _open(Path(files[0]))
        order = [n for _, n, _ in part]
    else:
        # Whole files first, then the pages: the other way round, filled-in forms get lost.
        doc, start = pymupdf.open(), {}
        for p in files:
            with _open(Path(p)) as src:
                start[p] = len(doc)
                place = {n: i for i, (q, n, _) in enumerate(part) if q == p}
                marks.append([1, names[p], min(place.values()) + 1])
                marks += [[level + 1, title, place[n - 1] + 1] for level, title, n in src.get_toc() if n - 1 in place]
                if p == files[0]:
                    doc.set_metadata(src.metadata)
                doc.insert_pdf(src)
                known = {}
                for n in place:   # joining leaves out how see-through colours blend
                    kind, group = src.xref_get_key(src[n].xref, "Group")
                    if kind != "null":
                        doc.xref_set_key(doc[start[p] + n].xref, "Group", _carry(src, doc, group, known))
        order = [start[p] + n for p, n, _ in part]
    if order != list(range(len(doc))):
        doc.select(order)
    if marks:
        level = 0
        for mark in marks:   # no level may be skipped
            level = mark[0] = min(mark[0], level + 1)
        doc.set_toc(marks)
    for i, (_, _, turn) in enumerate(part):
        if turn % 4:
            doc[i].set_rotation((doc[i].rotation + 90 * turn) % 360)
    pack = {"garbage": 4, "deflate": True, "use_objstms": 1, "encryption": pymupdf.PDF_ENCRYPT_NONE}
    doc.save(out, **pack)
    if squeeze:
        dpi, quality = squeeze
        # Black-and-white scans stay as they are: they're small already and blur badly.
        less = out.with_suffix(".less")
        try:
            doc.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality, bitonal=False)
            doc.save(less, **pack)
        except (pymupdf.mupdf.FzErrorBase, RuntimeError, ValueError):   # a picture too big to work on, for one
            less.unlink(missing_ok=True)
        if less.exists() and less.stat().st_size < out.stat().st_size * 0.98:
            less.replace(out)
        else:
            less.unlink(missing_ok=True)
    doc.close()


def _carry(src: pymupdf.Document, doc: pymupdf.Document, text: str, known: dict[int, int]) -> str:
    """A piece of one PDF for use in another, along with whatever it points to."""
    def moved(match: re.Match) -> str:
        old = int(match[1])
        if old not in known:
            new = known[old] = doc.get_new_xref()
            doc.update_object(new, _carry(src, doc, src.xref_object(old, compressed=True), known))
            if src.xref_is_stream(old):
                doc.update_stream(new, src.xref_stream(old))
        return f"{known[old]} 0 R"
    return re.sub(r"\b(\d+) \d+ R\b", moved, text)


def _content(doc: pymupdf.Document, page: pymupdf.Page) -> tuple:
    """Everything that makes up what a page shows: how it looks, what it says, and its pictures as stored."""
    zoom = min(60 / 72, 4000 / max(page.rect.width, page.rect.height))   # some posters are metres tall
    drawn = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pictures = sorted((i[2], i[3], hashlib.sha256(doc.xref_stream(i[0]) or b"").hexdigest()) for i in page.get_images(full=True))
    fields, links = len(list(page.widgets())), sorted(k["uri"] for k in page.get_links() if k.get("uri"))
    return drawn.width, drawn.height, hashlib.sha256(drawn.samples).hexdigest(), page.get_text(), pictures, fields, links


def _same(part: list, out: Path, along) -> bool:
    docs = {p: _open(Path(p)) for p in {p for p, _, _ in part}}
    same = True
    with pymupdf.open(out) as new:
        if len(new) != len(part):
            return False
        for i, (p, n, turn) in enumerate(part):
            page = docs[p][n]
            before = page.rotation
            page.set_rotation((before + 90 * turn) % 360)
            same = same and _content(docs[p], page) == _content(new, new[i])
            page.set_rotation(before)
            along(i)
    for d in docs.values():
        d.close()
    return same
