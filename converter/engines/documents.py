"""Documents, spreadsheets, slides, PDFs and ebooks.

These formats describe pages in different ways, so nothing here is claimed as
lossless; each target says what tends to change.
"""
from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
import sys
import tempfile
from pathlib import Path

import pymupdf
from PIL import Image

from ..core import WINDOWS, Cancelled, ConversionError, Target, cancel_event, have, read_text, run
from ..formats import FORMATS

TEXT = ("docx", "odt", "rtf", "doc")
MARKUP = ("md", "html", "rst", "tex")
SHEETS = ("xlsx", "ods", "xls")
SLIDES = ("pptx", "odp", "ppt")
EBOOKS = ("epub", "mobi", "azw3", "fb2")

PANDOC_IN = {"md": "markdown", "html": "html", "rst": "rst", "tex": "latex", "docx": "docx",
             "odt": "odt", "rtf": "rtf", "epub": "epub", "fb2": "fb2"}
PANDOC_OUT = {"md": "markdown", "html": "html5", "rst": "rst", "tex": "latex", "docx": "docx",
              "odt": "odt", "rtf": "rtf", "epub": "epub3", "txt": "plain"}
OFFICE_FILTER = {
    "txt": "txt:Text (encoded):UTF8", "html": "html:HTML:EmbedImages",
    # Every sheet, comma separated, UTF-8, values as shown.
    "csv": "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1",
}

LAYOUT = "Fonts and layout may shift slightly"
PLAIN = "Formatting is dropped"
PAGES = "Pages become pictures"


def _office() -> bool:
    return have("soffice")


def _choices(fmt: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if fmt in TEXT and _office():
        out |= {"pdf": LAYOUT, "docx": LAYOUT, "odt": LAYOUT, "rtf": LAYOUT, "doc": LAYOUT,
                "html": "Page layout is simplified", "txt": PLAIN, "png": PAGES}
    if fmt in SHEETS and _office():
        out |= {t: "Some formulas or styling may change" for t in SHEETS}
        out |= {"csv": "Values only: formulas, styling and charts are dropped", "pdf": "Formulas become fixed values",
                "html": "Formulas become fixed values"}
    if fmt in SLIDES and _office():
        out |= {t: "Animations and fonts may change" for t in SLIDES}
        out |= {"pdf": "Animations and notes are dropped", "png": PAGES, "jpg": PAGES}
    if fmt in MARKUP or fmt in ("docx", "odt", "rtf", "epub", "fb2"):
        if have("pandoc"):
            for t in ("docx", "odt", "html", "md", "epub", "rst", "tex", "txt", "rtf"):
                out.setdefault(t, PLAIN if t == "txt" else "Page styling is simplified")
            if _office():
                out.setdefault("pdf", "Page styling is simplified")
    if fmt == "txt":
        out |= {"html": "Line breaks kept, shown as plain text"}
        if _office():
            out |= {t: "Laid out on pages" for t in ("pdf", "docx", "odt", "rtf")}
    if fmt == "pdf":
        out |= {"docx": "Layout is worked out by guessing, so check the result", "txt": PLAIN}
        out |= {"png": PAGES, "jpg": PAGES, "tiff": PAGES,
                "html": "Layout is worked out by guessing, so check the result"}
    if fmt in EBOOKS and have("ebook-convert"):
        for t in ("epub", "mobi", "azw3", "fb2", "pdf", "docx", "txt"):
            out[t] = PLAIN if t == "txt" else "Styling may change between e-readers"
    if fmt in ("docx", "html", "md") and have("ebook-convert"):
        out.setdefault("azw3", "Page styling is simplified")
    out.pop(fmt, None)
    return out


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt == "txt":
        # Plain text in a page of its own can be read back exactly.
        exact = _printable(read_text(path))
        return [Target(t, t == "html" and exact, "Every character kept" if t == "html" and exact else note)
                for t, note in _choices(fmt).items()]
    if fmt == "pdf":
        _check_pdf(path)
    return [Target(t, False, note) for t, note in _choices(fmt).items()]


def _printable(text: str) -> bool:
    return not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text)


def _check_pdf(path: Path) -> None:
    import pypdf
    try:
        locked = pypdf.PdfReader(path).is_encrypted and not pypdf.PdfReader(path).decrypt("")
    except Exception as e:  # pypdf raises many unrelated errors on damaged files
        raise ConversionError("This PDF is damaged and couldn't be opened.") from e
    if locked:
        raise ConversionError("This PDF has a password. Unlock it first.")


# --- converting --------------------------------------------------------------

def _soffice(src: Path, target: str, outdir: Path) -> list[Path]:
    before = set(outdir.iterdir())
    # Each run gets its own profile; LibreOffice refuses to share one.
    with tempfile.TemporaryDirectory(prefix="lo-") as profile:
        run(["soffice", f"-env:UserInstallation={Path(profile).as_uri()}", "--headless", "--norestore",
             "--convert-to", OFFICE_FILTER.get(target, target), "--outdir", outdir, src], timeout=600)
    made = sorted(p for p in set(outdir.iterdir()) - before if p.suffix == f".{target}")
    if not made:
        raise ConversionError("LibreOffice couldn't open this file. It may be damaged or locked.")
    return made


def _own_images(node, media: Path, inline: bool):
    """Drop pictures that live outside the document, so nothing is fetched."""
    if isinstance(node, list):
        return [_own_images(n, media, inline) for n in node]
    if not isinstance(node, dict):
        return node
    if node.get("t") == "Image":
        attr, caption, (url, title) = node["c"]
        if not url.startswith("data:"):
            file = Path(url).resolve()
            if not (file.is_relative_to(media.resolve()) and file.is_file()):
                return {"t": "Span", "c": [["", [], []], _own_images(caption, media, inline)]}
            if inline:
                kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                url = f"data:{kind};base64,{base64.b64encode(file.read_bytes()).decode()}"
        return {"t": "Image", "c": [attr, caption, [url, title]]}
    return {k: _own_images(v, media, inline) for k, v in node.items()}


def _pandoc(src: Path, fmt: str, target: str, outdir: Path) -> Path:
    out, tree, media = outdir / f"out.{target}", outdir / "tree.json", outdir / "media"
    # Text formats can pull in other files, so they are read in a sandbox.
    # The rest carry their pictures inside, and those have to come out first.
    guard = ["--sandbox"] if fmt in MARKUP else [f"--extract-media={media}"]
    run(["pandoc", *guard, "-f", PANDOC_IN[fmt], "-t", "json", "-o", tree, src], timeout=600)
    doc = json.loads(tree.read_text("utf-8"))
    doc["blocks"] = _own_images(doc["blocks"], media, inline=target in ("md", "html"))
    tree.write_text(json.dumps(doc), "utf-8")
    run(["pandoc", "--standalone", "-f", "json", "-t", PANDOC_OUT[target],
         "-M", "pagetitle=Document", "-o", out, tree], timeout=600)
    return out


def _calibre(src: Path, target: str, outdir: Path) -> Path:
    out = outdir / f"out.{target}"
    with tempfile.TemporaryDirectory(prefix="cal-") as home:
        run(["ebook-convert", src, out], timeout=900,
            env={"QT_QPA_PLATFORM": "offscreen", "CALIBRE_CONFIG_DIRECTORY": home,
                 "QTWEBENGINE_CHROMIUM_FLAGS": "--no-sandbox"} if not WINDOWS else {"CALIBRE_CONFIG_DIRECTORY": home})
    return out


def _pdf_pages(pdf: Path, target: str, outdir: Path) -> list[Path]:
    pages = []
    with pymupdf.open(pdf) as doc:
        digits = len(str(len(doc)))
        for n, page in enumerate(doc, 1):
            if (event := cancel_event.get()) and event.is_set():
                raise Cancelled
            pix = page.get_pixmap(dpi=200)
            out = outdir / f"page-{n:0{digits}}.{FORMATS[target].ext}"
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            options = {"jpg": {"quality": 95, "subsampling": 0}, "tiff": {"compression": "tiff_lzw"}}
            image.save(out, {"jpg": "JPEG"}.get(target, target.upper()), dpi=(200, 200), **options.get(target, {}))
            pages.append(out)
    if not pages:
        raise ConversionError("This PDF has no pages.")
    return pages


def pdf_to_docx(src: str, out: str) -> None:
    from pdf2docx import Converter
    c = Converter(src)
    c.convert(out)
    c.close()


def _from_pdf(src: Path, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{target}"
    if target == "docx":
        # In its own process: it is slow, and this way it can be cancelled.
        me = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "converter"]
        run([*me, "--pdf-to-docx", src, out], timeout=1800, cwd=Path(__file__).resolve().parents[2])
        if not out.exists():
            raise ConversionError("This PDF couldn't be turned into a Word document.")
        return [out]
    if target in ("png", "jpg", "tiff"):
        return _pdf_pages(src, target, outdir)
    with pymupdf.open(src) as doc:
        if target == "txt":
            text = "\n\n".join(page.get_text(sort=True) for page in doc)
            if not text.strip():
                raise ConversionError("This PDF is made of pictures, so it has no text to take out.")
        else:
            body = "\n".join(page.get_text("html") for page in doc)
            text = f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>Document</title></head>\n<body>{body}</body></html>\n'
    out.write_text(text, "utf-8")
    return [out]


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    if fmt == "pdf":
        return _from_pdf(src, target, outdir)
    if fmt == "txt" and target == "html":
        out = outdir / "out.html"
        # Web pages turn Windows line endings into plain ones unless they are spelled out.
        text = html.escape(read_text(src), quote=False).replace("\r", "&#13;")
        out.write_text('<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>Text</title></head><body>'
                       f'<pre style="white-space:pre-wrap">\n{text}</pre></body></html>\n',
                       "utf-8", newline="")
        return [out]
    if fmt in EBOOKS or target in ("azw3", "mobi"):
        return [_calibre(src, target, outdir)]
    if target in ("png", "jpg"):
        return _pdf_pages(_soffice(src, "pdf", outdir)[0], target, outdir)
    office = _office() and fmt in (*TEXT, *SHEETS, *SLIDES, "txt")
    if office and (target in FORMATS and target not in ("md", "epub", "rst", "tex")):
        if fmt == "txt":  # say it is UTF-8, or LibreOffice may guess wrongly
            copy = outdir / "text.txt"
            copy.write_text("\ufeff" + read_text(src), "utf-8", newline="")
            src = copy
        return _soffice(src, target, outdir)
    if target == "pdf":
        return _soffice(_pandoc(src, fmt, "docx", outdir), "pdf", outdir)
    return [_pandoc(src, fmt, target, outdir)]


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    if (fmt, target) != ("txt", "html"):
        return False
    page = outs[0].read_bytes().decode("utf-8")
    body = page[page.index("pre-wrap\">\n") + 11: page.rindex("</pre>")]
    return html.unescape(body) == read_text(src)
