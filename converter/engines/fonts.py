"""TrueType/OpenType fonts and their web wrappers."""
from __future__ import annotations

from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError

from ..core import ConversionError, Target

FONTS = ("ttf", "otf", "woff", "woff2")


def _open(path: Path) -> TTFont:
    try:
        return TTFont(path, recalcBBoxes=False, recalcTimestamp=False)
    except (TTLibError, OSError, AssertionError) as e:
        raise ConversionError(f"This font couldn't be read: {e}") from e


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt not in FONTS:
        return []
    with _open(path) as font:
        plain = "otf" if font.sfntVersion == "OTTO" else "ttf"
        signed = "DSIG" in font
    out = []
    for t in (plain, "woff2", "woff"):
        if t != fmt:
            note = "Every glyph kept"
            if signed and t == "woff2":
                note += "; the digital signature can't be carried over"
            out.append(Target(t, True, note))
    return out


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{target}"
    with _open(src) as font:
        font.flavor = target if target.startswith("woff") else None
        if target == "woff2" and "DSIG" in font:
            del font["DSIG"]
        font.save(out, reorderTables=False)
    return [out]


def _head(font: TTFont) -> dict:
    # The container rewrites these three; they describe packing, not the font.
    skip = {"checkSumAdjustment", "indexToLocFormat", "flags"}
    values = {k: v for k, v in vars(font["head"]).items() if k not in skip}
    return {**values, "flags": font["head"].flags & ~(1 << 11)}


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    with _open(src) as a, _open(outs[0]) as b:
        tables = {t for t in a.reader.keys() if t != "DSIG"}
        if tables != {t for t in b.reader.keys() if t != "DSIG"}:
            return False
        for tag in tables - {"loca"}:
            if tag == "head":
                ok = _head(a) == _head(b)
            elif a.reader[tag] == b.reader[tag]:
                ok = True
            elif tag == "glyf":
                order = a.getGlyphOrder()
                ok = order == b.getGlyphOrder() and all(
                    a["glyf"][g] == b["glyf"][g] for g in order)
            elif tag == "hmtx":
                ok = a["hmtx"].metrics == b["hmtx"].metrics
            else:
                ok = False
            if not ok:
                return False
    return True
