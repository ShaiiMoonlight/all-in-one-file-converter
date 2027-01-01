"""A small picture of a file, for finding it at a glance. Never used for converting."""
from __future__ import annotations

import io
import threading
from pathlib import Path

import resvg_py
from PIL import Image, ImageOps

from .core import ConversionError, magick, read_text, run
from .engines import images, pdf
from .formats import FORMATS

SIDES = (640, 1600)            # a tile, and one file filling the window
WAVE = "#8b8b93"               # shows on both light and dark
making = threading.Semaphore(2)   # conversions matter more


def has(fmt: str | None) -> bool:
    return fmt == "pdf" or (fmt in FORMATS and FORMATS[fmt].family in ("image", "video", "audio"))


def _jpeg(im: Image.Image, side: int) -> bytes:
    im = ImageOps.exif_transpose(im)
    if im.mode == "I;16":
        im = im.point(lambda v: v / 257).convert("L")
    im.thumbnail((side, side), Image.Resampling.LANCZOS, reducing_gap=2)
    if im.has_transparency_data:
        rgba = im.convert("RGBA")
        im = Image.new("RGB", im.size, "white")
        im.paste(rgba, mask=rgba.getchannel("A"))
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=84)
    return out.getvalue()


def _image(path: Path, fmt: str, side: int) -> bytes:
    if fmt == "svg":
        return _jpeg(Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=read_text(path), width=side)))), side)
    if fmt in images.MAGICK_ONLY:
        return run([magick(), f"{path}[0]", "-colorspace", "sRGB", "-background", "white", "-flatten",
                    "-thumbnail", f"{side}x{side}>", "-depth", "8", "jpeg:-"], timeout=60)
    with Image.open(path) as im:
        im.draft("RGB", (side, side))   # a big JPG needn't be read in full
        return _jpeg(im, side)


def _video(path: Path, side: int) -> bytes:
    for at in (1, 0):   # the very first picture is often black, but a short video may have no other
        data = run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at:.2f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                    "-vf", f"scale='min({side},iw)':-2", "-pix_fmt", "yuvj420p", "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "-"],
                   timeout=60)
        if data:
            return data
    raise ConversionError("This video has no picture.")


def _sound(path: Path, side: int) -> bytes:
    return run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-filter_complex",
                f"[0:a:0]aformat=channel_layouts=mono,showwavespic=s={side}x{side // 2}:colors={WAVE}:scale=sqrt", "-frames:v", "1",
                "-c:v", "png", "-f", "image2pipe", "-"], timeout=300)


def picture(path: Path, fmt: str, side: int) -> bytes:
    with making:
        family = FORMATS[fmt].family
        if fmt == "pdf":
            return pdf.picture(path, 0, side)
        return _image(path, fmt, side) if family == "image" else _video(path, side) if family == "video" else _sound(path, side)
