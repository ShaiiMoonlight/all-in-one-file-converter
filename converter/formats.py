"""Every format the converter knows: id -> (label, extension, family)."""
from __future__ import annotations

from typing import NamedTuple


class Format(NamedTuple):
    label: str
    ext: str
    family: str


def _family(family: str, **items: str) -> dict[str, Format]:
    out = {}
    for fid, label in items.items():
        label, _, ext = label.partition("|")
        out[fid] = Format(label, ext or fid, family)
    return out


FORMATS: dict[str, Format] = {
    **_family("image", png="PNG", tiff="TIFF|tif", webp="WebP", jxl="JPEG XL", jp2="JPEG 2000",
              bmp="BMP", gif="GIF", ppm="PPM", tga="TGA", jpg="JPG", avif="AVIF", heic="HEIC",
              ico="ICO", svg="SVG", psd="Photoshop|psd", exr="OpenEXR|exr", hdr="Radiance HDR|hdr"),
    **_family("audio", flac="FLAC", wav="WAV", m4a="M4A", aiff="AIFF", wv="WavPack|wv", mka="MKA",
              mp3="MP3", ogg="OGG", opus="Opus", aac="AAC", wma="WMA", ac3="AC3", amr="AMR"),
    **_family("video", mp4="MP4", mkv="MKV", mov="MOV", webm="WebM", avi="AVI", ts="MPEG-TS|ts",
              mpg="MPEG|mpg", wmv="WMV", flv="FLV", ogv="OGV", **{"3gp": "3GP"}),
    **_family("document", pdf="PDF", docx="Word|docx", odt="OpenDocument text|odt", rtf="RTF",
              doc="Word 97–2003|doc", txt="Plain text|txt", html="HTML", md="Markdown|md",
              rst="reStructuredText|rst", tex="LaTeX|tex"),
    **_family("ebook", epub="EPUB", mobi="MOBI", azw3="Kindle AZW3|azw3", fb2="FictionBook|fb2"),
    **_family("spreadsheet", xlsx="Excel|xlsx", ods="OpenDocument sheet|ods",
              xls="Excel 97–2003|xls"),
    **_family("slides", pptx="PowerPoint|pptx", odp="OpenDocument slides|odp",
              ppt="PowerPoint 97–2003|ppt"),
    **_family("data", json="JSON", jsonl="JSON Lines|jsonl", yaml="YAML", toml="TOML", csv="CSV",
              tsv="TSV", xml="XML"),
    **_family("archive", zip="ZIP", **{"7z": "7Z"}, tar="TAR", tgz="TAR.GZ|tar.gz",
              tbz="TAR.BZ2|tar.bz2", txz="TAR.XZ|tar.xz", tzst="TAR.ZST|tar.zst", rar="RAR",
              iso="ISO disc image|iso", cab="CAB", gz="GZ", bz2="BZ2", xz="XZ"),
    **_family("comic", cbz="Comic CBZ|cbz", cb7="Comic CB7|cb7", cbt="Comic CBT|cbt",
              cbr="Comic CBR|cbr"),
    **_family("font", ttf="TrueType|ttf", otf="OpenType|otf", woff="WOFF", woff2="WOFF2"),
    **_family("subtitle", srt="SRT", vtt="WebVTT|vtt", ass="ASS"),
    **_family("model", stl="STL", obj="OBJ", ply="PLY", glb="GLB", off="OFF",
              **{"3mf": "3MF"}),
}

ALIASES = {
    "jpeg": "jpg", "jpe": "jpg", "jfif": "jpg", "tif": "tiff", "heif": "heic", "hif": "heic",
    "j2k": "jp2", "jpf": "jp2", "pgm": "ppm", "pbm": "ppm", "pnm": "ppm", "apng": "png",
    "aif": "aiff", "aifc": "aiff", "oga": "ogg", "m4b": "m4a", "wave": "wav",
    "m4v": "mp4", "m2ts": "ts", "mts": "ts", "mpeg": "mpg", "vob": "mpg", "qt": "mov",
    "htm": "html", "xhtml": "html", "markdown": "md", "text": "txt", "log": "txt", "latex": "tex",
    "azw": "mobi", "prc": "mobi", "xlsm": "xlsx", "xltx": "xlsx", "docm": "docx", "dotx": "docx",
    "pptm": "pptx", "ppsx": "pptx", "yml": "yaml", "ndjson": "jsonl", "tab": "tsv",
    "tar.gz": "tgz", "tar.bz2": "tbz", "tbz2": "tbz", "tar.xz": "txz", "tar.zst": "tzst",
    "ssa": "ass",
}


def from_extension(name: str) -> str | None:
    parts = name.lower().rsplit(".", 2)
    for ext in (".".join(parts[-2:]), parts[-1]):
        ext = ALIASES.get(ext, ext)
        if len(parts) > 1 and ext in FORMATS:
            return ext
    return None


def stem(name: str) -> str:
    low = name.lower()
    for ext in ("tar.gz", "tar.bz2", "tar.xz", "tar.zst"):
        if low.endswith("." + ext):
            return name[: -len(ext) - 1]
    base, dot, _ = name.rpartition(".")
    return base if dot and base else name
