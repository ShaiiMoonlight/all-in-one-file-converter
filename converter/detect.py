"""Work out what a file really is. Content wins; the extension only settles ties."""
from __future__ import annotations

import bz2
import gzip
import json
import lzma
import zipfile
from pathlib import Path

from . import core
from .formats import FORMATS, from_extension

TEXT_FAMILIES = {"data", "document", "subtitle"}
TEXT_FORMATS = {f for f, v in FORMATS.items() if v.family in TEXT_FAMILIES} - {
    "pdf", "docx", "odt", "doc", "rtf"} | {"svg", "obj", "off"}

MAGIC = [
    (b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"BM", "bmp"),
    (b"II*\0", "tiff"), (b"MM\0*", "tiff"), (b"II+\0", "tiff"), (b"MM\0+", "tiff"),
    (b"\0\0\0\x0cjP  ", "jp2"), (b"\xff\x4f\xff\x51", "jp2"),
    (b"\xff\x0a", "jxl"), (b"\0\0\0\x0cJXL ", "jxl"), (b"\0\0\1\0", "ico"),
    (b"8BPS", "psd"), (b"v/1\1", "exr"), (b"#?RADIANCE", "hdr"), (b"#?RGBE", "hdr"),
    (b"fLaC", "flac"), (b"wvpk", "wv"), (b"#!AMR", "amr"), (b"\x0b\x77", "ac3"),
    (b"FLV\1", "flv"), (b"\0\0\1\xba", "mpg"), (b"\0\0\1\xb3", "mpg"),
    (b"%PDF-", "pdf"), (b"{\\rtf", "rtf"),
    (b"7z\xbc\xaf\x27\x1c", "7z"), (b"Rar!\x1a\x07", "rar"), (b"MSCF", "cab"),
    (b"wOFF", "woff"), (b"wOF2", "woff2"), (b"OTTO", "otf"), (b"\0\1\0\0", "ttf"),
    (b"true", "ttf"), (b"glTF", "glb"), (b"ply\n", "ply"), (b"ply\r", "ply"),
]
COMICS = {"zip": "cbz", "7z": "cb7", "tar": "cbt", "rar": "cbr"}


def _zip_kind(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            mime = z.read("mimetype")[:100].decode("ascii", "replace") if "mimetype" in names else ""
    except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError):
        return "zip"
    if "epub" in mime:
        return "epub"
    for key, fid in (("opendocument.text", "odt"), ("opendocument.spreadsheet", "ods"),
                     ("opendocument.presentation", "odp")):
        if key in mime:
            return fid
    for part, fid in (("word/document.xml", "docx"), ("xl/workbook.xml", "xlsx"),
                      ("ppt/presentation.xml", "pptx"), ("3D/3dmodel.model", "3mf")):
        if part in names:
            return fid
    return "zip"


def _iso_bmff(head: bytes, ext: str | None) -> str:
    brands = {head[8:12]} | {head[i:i + 4] for i in range(16, min(len(head), 64), 4)}
    major = head[8:12]
    if major in (b"avif", b"avis"):
        return "avif"
    if major in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"heim", b"heis"):
        return "avif" if b"avif" in brands else "heic"
    if major == b"qt  ":
        return "mov"
    if major in (b"M4A ", b"M4B "):
        return "m4a"
    if major.startswith(b"3g"):
        return "3gp"
    return ext if ext in ("mp4", "m4a", "mov", "3gp") else "mp4"


def _ole(path: Path, ext: str | None) -> str | None:
    if ext in ("doc", "xls", "ppt"):
        return ext
    data = path.read_bytes()
    for name, fid in (("WordDocument", "doc"), ("Workbook", "xls"), ("PowerPoint Document", "ppt")):
        if name.encode("utf-16-le") in data:
            return fid
    return None


def _unwraps_to_tar(opener, path: Path) -> bool:
    try:
        with opener(path) as f:
            return f.read(262)[257:] == b"ustar"
    except (OSError, EOFError, lzma.LZMAError):
        return False


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return bool(head) and not any(b < 9 or 13 < b < 27 for b in head)


def _text_kind(path: Path, head: bytes, ext: str | None) -> str | None:
    start = head.decode("utf-8", "replace").lstrip("\ufeff \t\r\n")
    if ext == "stl" or (start.startswith("solid") and "facet" in start):
        return "stl"
    if "<svg" in start[:2000] and ext not in ("html", "md"):
        return "svg"
    if ext == "ply":
        return "ply"
    if ext == "fb2" or "<FictionBook" in start[:1000]:
        return "fb2"
    if ext in TEXT_FORMATS:
        return ext
    if start.startswith("WEBVTT"):
        return "vtt"
    if start.startswith("[Script Info]"):
        return "ass"
    if start[:200].lower().startswith(("<!doctype html", "<html")):
        return "html"
    if start.startswith("<?xml"):
        return "xml"
    if start[:1] in ("{", "[") and path.stat().st_size < 50_000_000:
        try:
            json.loads(core.read_text(path))
            return "json"
        except (ValueError, RecursionError):
            pass
    return "txt"


def detect(path: Path, name: str) -> str | None:
    ext = from_extension(name)
    with open(path, "rb") as f:
        head = f.read(4096)
        f.seek(32769)
        iso = f.read(5) == b"CD001"
    if not head:
        return None

    if head.startswith((b"PK\3\4", b"PK\5\6")):
        kind = _zip_kind(path)
        return "cbz" if kind == "zip" and ext in COMICS.values() else kind
    if head[4:8] == b"ftyp":
        return _iso_bmff(head, ext)
    if head[4:8] in (b"moov", b"mdat", b"wide", b"free") and ext in ("mov", "mp4", "m4a"):
        return ext
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _ole(path, ext)
    if head.startswith((b"RIFF", b"RF64")):
        return {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(head[8:12])
    if head.startswith(b"FORM") and head[8:12] in (b"AIFF", b"AIFC"):
        return "aiff"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        if b"webm" in head[:64]:
            return "webm"
        return "mka" if ext == "mka" else "mkv"
    if head.startswith(b"OggS"):
        if b"theora" in head[:200]:
            return "ogv"
        return "opus" if b"OpusHead" in head[:200] else "ogg"
    if head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
        return "wma" if ext == "wma" else "wmv"
    for magic, opener, plain, tarred in (
        (b"\x1f\x8b", gzip.open, "gz", "tgz"), (b"BZh", bz2.open, "bz2", "tbz"),
        (b"\xfd7zXZ\0", lzma.open, "xz", "txz")):
        if head.startswith(magic):
            return tarred if _unwraps_to_tar(opener, path) else plain
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "tzst" if ext == "tzst" else None
    if head[257:262] == b"ustar":
        return "cbt" if ext in COMICS.values() else "tar"
    if head[60:68] == b"BOOKMOBI":
        return "azw3" if ext == "azw3" else "mobi"
    if head.startswith(b"ID3") or (head[0] == 0xFF and head[1:2] and head[1] & 0xE0 == 0xE0
                                   and not head.startswith((b"\xff\xd8", b"\xff\x4f", b"\xff\xfe",
                                                            b"\xff\x0a"))):
        return "aac" if head[0] == 0xFF and head[1] & 0xF6 == 0xF0 else "mp3"
    if head[0] == 0x47 and head[188:189] == b"\x47" or head[4:5] == b"\x47" and head[196:197] == b"\x47":
        return "ts"
    if head[:1] == b"P" and head[1:2] in b"123456" and head[2:3].isspace():
        return "ppm"
    for magic, fid in MAGIC:
        if head.startswith(magic):
            if fid in COMICS and ext in COMICS.values():
                return COMICS[fid]
            if fid in ("bmp", "ac3", "ttf") and _looks_like_text(head):
                break
            return fid
    if iso:
        return "iso"
    if _looks_like_text(head):
        return _text_kind(path, head, ext)
    if ext in ("tga", "stl"):  # these binary formats have no signature
        return ext
    return None
