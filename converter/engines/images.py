"""Pictures. Pillow does most of the work; ImageMagick handles deep colour.

Pillow quietly cuts 16-bit colour down to 8, so such files are spotted from
their headers first and kept away from it.
"""
from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass
from pathlib import Path

import img2pdf
import pillow_heif
import pypdf
import resvg_py
from PIL import Image, ImageCms, ImageOps, ImageSequence

from ..core import ConversionError, Target, magick, read_text, run

try:
    import pillow_jxl  # noqa: F401  (registers JPEG XL with Pillow)
    HAVE_JXL = True
except ImportError:
    HAVE_JXL = False

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 500_000_000
warnings.simplefilter("ignore", Image.DecompressionBombWarning)

PILLOW = ("png", "tiff", "webp", "jxl", "jp2", "bmp", "gif", "ppm", "tga", "jpg", "avif", "heic", "ico")
MAGICK_ONLY = ("psd", "exr", "hdr")
TARGETS = ("png", "webp", "tiff", "jxl", "jp2", "bmp", "tga", "ppm", "gif", "pdf",
           "jpg", "avif", "heic", "ico")
SAVE_AS = {"jpg": "JPEG", "jp2": "JPEG2000", "heic": "HEIF"}
ANIMATED = ("png", "webp", "gif")
MULTIPAGE = ("tiff", "pdf")
NO_ALPHA = ("bmp", "ppm", "pdf", "jpg")
NO_PROFILE = ("bmp", "ppm", "tga", "gif", "ico")
LOSSY = {"jpg": "JPG always discards some detail", "avif": "Saved at high quality, not exact",
         "heic": "Saved at high quality, not exact", "ico": "Shrunk to icon sizes"}


@dataclass
class Info:
    mode: str
    size: tuple[int, int]
    frames: int
    animated: bool
    alpha: bool
    profile: bool   # a colour profile other than plain sRGB
    deep: bool      # more than 8 bits per colour channel
    extra: str = ""


def _open(path: Path) -> Image.Image:
    try:
        im = Image.open(path)
        im.load()
        return im
    except Image.DecompressionBombError as e:
        raise ConversionError("This image is too large to open safely.") from e
    except Exception as e:  # damaged files make decoders raise many kinds of error
        raise ConversionError(f"This image couldn't be read: {e}") from e


def _is_deep(im: Image.Image, path: Path, fmt: str) -> bool:
    if im.mode in ("I", "F") or im.mode.startswith("I;16") and im.mode != "I;16":
        return True
    if im.mode == "I;16":
        return False  # Pillow keeps 16-bit greyscale intact
    if fmt == "tiff":
        return max(im.tag_v2.get(258, (8,))) > 8
    with open(path, "rb") as f:
        head = f.read(1 << 20)
    if fmt == "png":
        return head[24] == 16
    if fmt == "avif":
        i = head.find(b"av1C")
        return i > 0 and bool(head[i + 6] & 0x40)
    if fmt == "heic":
        i = head.find(b"hvcC")
        return i > 0 and head[i + 4 + 17] & 7 > 0
    if fmt == "jp2":
        i = head.find(b"\xff\x51")  # image size marker: Ssiz byte follows 38 more
        return i > 0 and (head[i + 40] & 0x7F) + 1 > 8
    if fmt == "ppm":
        return head[1:2] in b"2356" and _ppm_max(head) > 255
    if fmt == "jxl":
        return _jxl_deep(path)
    return False


def _ppm_max(head: bytes) -> int:
    words = [w for line in head[:2000].split(b"\n") for w in line.split(b"#")[0].split()]
    return int(words[3]) if len(words) > 3 and words[3].isdigit() else 255


def _jxl_deep(path: Path) -> bool:
    """The Pillow plugin always hands back 8 bits, so read the depth itself."""
    data = path.read_bytes()[:1 << 16]
    if data[:2] != b"\xff\x0a":
        i = data.find(b"\xff\x0a")
        if i < 0:
            return True
        data = data[i:]
    bits, pos = int.from_bytes(data[2:64], "little"), 0

    def take(n):
        nonlocal pos
        value = bits >> pos & ((1 << n) - 1)
        pos += n
        return value

    def size_value(small):
        return take(5) if small else take((9, 13, 18, 30)[take(2)])

    small = take(1)
    size_value(small)
    if take(3) == 0:
        size_value(small)
    if take(1):          # everything default: 8 bits
        return False
    if take(1):          # extra fields: orientation, intrinsic size, preview, animation
        take(3)
        if take(1) or take(1) or take(1):
            return True  # rare; treat as unknown rather than promise too much
    if take(1):
        return True      # floating point
    return (8, 10, 12)[choice] > 8 if (choice := take(2)) < 3 else take(6) + 1 > 8


def _plain_srgb(im: Image.Image) -> bool:
    icc = im.info.get("icc_profile")
    if not icc:
        return True
    try:
        name = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc)))
        return "srgb" in name.lower()
    except (ImageCms.PyCMSError, OSError):
        return False


def inspect(path: Path, fmt: str) -> Info:
    im = _open(path)
    frames = getattr(im, "n_frames", 1)
    extra = ""
    if fmt == "jpg" and frames > 1:  # phones tuck an HDR map or depth image in here
        frames, extra = 1, "the photo's hidden HDR or depth layer is dropped"
    if fmt == "ico" and len(im.info.get("sizes", ())) > 1:
        extra = "only the largest icon size is used"
    alpha = im.has_transparency_data
    animated = frames > 1 and fmt in ("gif", "png", "webp", "avif", "jxl")
    if frames > 1 and not alpha:
        alpha = any(f.has_transparency_data for f in ImageSequence.Iterator(im))
    return Info(im.mode, im.size, frames, animated, alpha, not _plain_srgb(im),
                _is_deep(im, path, fmt), extra)


def _colours_fit_gif(path: Path) -> bool:
    with Image.open(path) as im:
        for frame in ImageSequence.Iterator(im):
            colours = frame.convert("RGBA").getcolors(256)
            if colours is None or any(c[3] not in (0, 255) for _, c in colours):
                return False
            if len(colours) == 256 and any(c[3] == 0 for _, c in colours):
                return False
    return True


def _loss(i: Info, t: str, path: Path, fmt: str) -> str | None:
    """Why this picture can't go to this format exactly, or None if it can."""
    if t in LOSSY:
        return LOSSY[t]
    if i.deep:
        if t in ("png", "tiff") and fmt in ("png", "tiff", "ppm") and i.frames == 1 \
                and i.mode not in ("I", "F", "CMYK"):
            return None
        return "Reduced to 8-bit colour"
    if i.mode == "I;16" and t not in ("png", "tiff"):
        return "Reduced to 8-bit colour"
    if i.mode in ("CMYK", "YCbCr", "LAB", "HSV") and not (i.mode == "CMYK" and t == "tiff"):
        return "Print colours are converted to screen colours"
    if i.animated and t not in ANIMATED:
        return "Animation becomes separate pictures" if t not in MULTIPAGE else "Animation timing is dropped"
    if i.alpha and t in NO_ALPHA:
        return "Transparency becomes white"
    if i.profile and t in NO_PROFILE:
        return "The colour profile is dropped, so colours may shift"
    if t == "webp" and max(i.size) > 16383:
        return "WebP can't hold a picture this large, so it is shrunk"
    if t == "gif" and (i.frames > 1 and not i.animated):
        return "Pages become separate pictures"
    if t == "gif" and not _colours_fit_gif(path):
        return "GIF only holds 256 colours"
    return None


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt == "svg":
        return [Target(t, False, "Shapes become pixels") for t in ("png", "webp", "pdf", "tiff", "jpg")]
    if fmt in MAGICK_ONLY:
        note = "Layers are merged" if fmt == "psd" else "Reduced to 8-bit colour"
        return [Target(t, False, note) for t in TARGETS if _usable(t)] if magick() else []
    if fmt not in PILLOW:
        return []
    info = inspect(path, fmt)
    out = []
    for t in TARGETS:
        if t == fmt or not _usable(t):
            continue
        if info.deep and not magick():
            continue
        loss = _loss(info, t, path, fmt)
        note = loss or "Every pixel kept"
        if info.extra:
            note += "; " + info.extra
        out.append(Target(t, loss is None, note))
    return out


def _usable(t: str) -> bool:
    return HAVE_JXL if t == "jxl" else True


# --- converting --------------------------------------------------------------

def _flatten(im: Image.Image) -> Image.Image:
    if not im.has_transparency_data:
        return im
    rgba = im.convert("RGBA")
    page = Image.new("RGB", im.size, "white")
    page.paste(rgba, mask=rgba.getchannel("A"))
    return page


def _prepare(im: Image.Image, t: str) -> tuple[Image.Image, dict]:
    """Bring one frame to a mode the target can hold, turned the right way up."""
    meta = {}
    icc = im.info.get("icc_profile")
    dpi = im.info.get("dpi")
    exif = im.getexif()
    im = ImageOps.exif_transpose(im)
    exif.pop(0x0112, None)
    if im.mode in ("CMYK", "LAB", "YCbCr", "HSV") and not (im.mode == "CMYK" and t == "tiff"):
        im, icc = im.convert("RGB"), None
    if im.mode == "I;16" and t not in ("png", "tiff"):
        im = im.point(lambda v: v / 257).convert("L")
    if im.mode in ("P", "PA"):
        im = im.convert("RGBA" if im.has_transparency_data else "RGB")
    elif im.mode in ("RGB", "L", "1") and "transparency" in im.info:
        im = im.convert("RGBA")
    if t in NO_ALPHA:
        im = _flatten(im)
    if im.mode == "1" and t in ("webp", "jp2", "jxl", "tga", "jpg", "avif", "heic"):
        im = im.convert("L")
    if t in ("webp", "avif", "heic", "ico") and im.mode in ("L", "LA"):
        im = im.convert("RGBA" if im.mode == "LA" else "RGB")
    if t == "tga" and im.mode == "LA":
        im = im.convert("RGBA")
    if icc and t not in NO_PROFILE:
        meta["icc_profile"] = icc
    if len(exif) and t in ("png", "webp", "tiff", "jpg", "avif", "heic", "jxl"):
        # TIFF keeps its own layout tags, which must not be copied across.
        meta["exif"] = _camera_tags(exif) if t == "tiff" else exif.tobytes()
    if dpi and t in ("png", "tiff", "jpg", "bmp"):
        meta["dpi"] = dpi
    return im, meta


def _camera_tags(exif: Image.Exif) -> Image.Exif:
    keep = Image.Exif()
    for tag in (0x010E, 0x010F, 0x0110, 0x0131, 0x0132, 0x013B, 0x8298, 0x8769, 0x8825):
        if tag in exif:
            keep[tag] = exif.get_ifd(tag) if tag in (0x8769, 0x8825) else exif[tag]
    return keep


OPTIONS = {
    "tiff": {"compression": "tiff_lzw"}, "webp": {"lossless": True, "exact": True, "quality": 80},
    "jxl": {"lossless": True}, "jp2": {"irreversible": False},
    "jpg": {"quality": 95, "subsampling": 0}, "avif": {"quality": 90},
    "heic": {"quality": 90},
}


def _save(im: Image.Image, t: str, out: Path) -> None:
    im, meta = _prepare(im, t)
    options = dict(OPTIONS.get(t, {}))
    if t == "webp" and max(im.size) > 16383:
        im.thumbnail((16383, 16383), Image.Resampling.LANCZOS)
    if t == "ico":
        size = min(256, max(im.size))
        im = ImageOps.pad(im.convert("RGBA"), (size, size), Image.Resampling.LANCZOS, (0, 0, 0, 0))
        options["sizes"] = [(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= size] or [(size, size)]
    if t == "gif":
        im = _to_palette(im)
        if "transparency" in im.info:
            options["transparency"] = im.info["transparency"]
        options["optimize"] = False
    try:
        im.save(out, SAVE_AS.get(t, t.upper()), **options, **meta)
    except (OSError, ValueError, RuntimeError, KeyError) as e:
        raise ConversionError(f"{t.upper()} can't hold this picture: {e}") from e


def _to_palette(im: Image.Image) -> Image.Image:
    """Exact palette when the colours fit, otherwise the closest 256."""
    rgba = im.convert("RGBA")
    colours = rgba.getcolors(256)
    if colours is None or any(c[3] not in (0, 255) for _, c in colours):
        return im if im.mode in ("RGB", "RGBA") else rgba
    solid = [c[:3] for _, c in colours if c[3]]
    clear = len(solid) < len(colours)
    if len(solid) + clear > 256:
        return rgba
    index = {(*c, 255): n for n, c in enumerate(solid)}
    data = rgba.tobytes()
    out = Image.new("P", im.size)
    out.putdata([index.get(tuple(data[i:i + 4]), len(solid)) for i in range(0, len(data), 4)])
    out.putpalette([v for c in solid for v in c] + ([0, 0, 0] if clear else []))
    if clear:
        out.info["transparency"] = len(solid)
    return out


def _save_animation(im: Image.Image, t: str, out: Path) -> None:
    frames, times = [], []
    for frame in ImageSequence.Iterator(im):
        frame.load()  # WebP only knows a frame's time once it is decoded
        times.append(frame.info.get("duration", 0) or 0)
        frames.append(frame.convert("RGBA"))
    # A GIF without a loop instruction plays once; in the others 0 means forever.
    loop = im.info.get("loop", 1)
    if t == "gif":
        frames = [_to_palette(f) for f in frames]
        options = {"disposal": 2, "optimize": False}
        if "loop" not in im.info:
            loop = None
    elif t == "webp":
        options = {"lossless": True, "exact": True, "quality": 80}
    else:
        options = {}
    if loop is not None:
        options["loop"] = loop
    frames[0].save(out, t.upper(), save_all=True, append_images=frames[1:], duration=times, **options)


def _to_8bit(src: Path, outdir: Path) -> Path:
    mid = outdir / "deep.png"
    first = f"{src}[0]" if src.suffix in (".psd", ".tiff", ".tif") else str(src)
    run([magick(), first, "-colorspace", "sRGB", "-depth", "8", f"png:{mid}"], timeout=900)
    return mid


def _pdf(src: Path, fmt: str, pages: list[Image.Image], outdir: Path) -> Path:
    """JPEG data goes in as it is; anything else is packed without loss."""
    if fmt == "jpg" and pages[0].mode in ("L", "RGB", "CMYK"):
        parts = [src.read_bytes()]
    else:
        parts = []
        for page in pages:
            im, meta = _prepare(page, "pdf")
            if im.mode == "I;16":
                im = im.point(lambda v: v / 257).convert("L")
            if im.mode == "1":  # PDF readers disagree on which bit is black
                im = im.convert("L")
            buf = io.BytesIO()
            im.save(buf, "PNG", **{k: v for k, v in meta.items() if k in ("icc_profile", "dpi")})
            parts.append(buf.getvalue())
    out = outdir / "out.pdf"
    try:
        out.write_bytes(img2pdf.convert(parts, rotation=img2pdf.Rotation.ifvalid))
    except Exception as e:  # img2pdf defines a dozen unrelated error types
        raise ConversionError(f"PDF can't hold this picture: {e}") from e
    return out


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{'tif' if target == 'tiff' else target}"
    if fmt == "svg":
        mid = outdir / "svg.png"
        try:
            mid.write_bytes(resvg_py.svg_to_bytes(svg_string=read_text(src), zoom=4 if target == "pdf" else 2))
        except (ValueError, RuntimeError, OSError) as e:
            raise ConversionError(f"This SVG couldn't be drawn: {e}") from e
        if target == "png":
            return [mid.rename(out)]
        src, fmt = mid, "png"
    elif fmt in MAGICK_ONLY:
        src, fmt = _to_8bit(src, outdir), "png"
    else:
        info = inspect(src, fmt)
        if info.deep:
            if _loss(info, target, src, fmt) is None:
                extra = ["-define", "png:bit-depth=16"] if target == "png" else ["-compress", "LZW"]
                run([magick(), src, "-auto-orient", *extra, f"{target}:{out}"], timeout=900)
                return [out]
            if info.frames == 1:
                src, fmt = _to_8bit(src, outdir), "png"

    im = _open(src)
    frames = 1 if fmt == "jpg" else getattr(im, "n_frames", 1)
    if frames == 1:
        if target == "pdf":
            return [_pdf(src, fmt, [im], outdir)]
        _save(im, target, out)
        return [out]
    if target in ANIMATED and fmt != "tiff" and fmt != "heic":
        _save_animation(im, target, out)
        return [out]
    pages = [f.copy() for f in ImageSequence.Iterator(im)]
    if target == "pdf":
        return [_pdf(src, fmt, pages, outdir)]
    if target == "tiff":
        ready = [_prepare(p, "tiff")[0] for p in pages]
        ready[0].save(out, "TIFF", save_all=True, append_images=ready[1:], compression="tiff_lzw")
        return [out]
    outs = []
    for n, page in enumerate(pages, 1):
        one = outdir / f"{n:0{len(str(frames))}}{out.suffix}"
        _save(page, target, one)
        outs.append(one)
    return outs


# --- checking ----------------------------------------------------------------

def _pixels(im: Image.Image) -> tuple:
    im = ImageOps.exif_transpose(im)
    if im.mode == "I;16" or im.mode == "CMYK":
        return im.size, im.mode, im.tobytes()
    return im.size, "RGBA", im.convert("RGBA").tobytes()


def _visible(im: Image.Image) -> bytes:
    """Pixels with whatever hides under full transparency blanked out."""
    rgba = im.convert("RGBA")
    clean = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    clean.paste(rgba, mask=rgba.getchannel("A").point(lambda a: 255 if a else 0))
    return clean.tobytes()


def _timeline(path: Path) -> list[tuple]:
    """Frames with their times; neighbours that look the same count as one."""
    out: list[list] = []
    with Image.open(path) as im:
        for frame in ImageSequence.Iterator(im):
            frame.load()
            ms = frame.info.get("duration", 0) or 0
            digest = hashlib.sha256(_visible(frame)).hexdigest()
            if out and out[-1][0] == digest:
                out[-1][1] += ms
            else:
                out.append([digest, ms])
    return [tuple(x) for x in out]


def _deep_digest(path: Path, fmt: str) -> str:
    return hashlib.sha256(run([magick(), f"{fmt}:{path}", "-auto-orient", "-depth", "16", "RGBA:-"],
                              timeout=900)).hexdigest()


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    info = inspect(src, fmt)
    if info.deep:
        return _deep_digest(src, fmt) == _deep_digest(outs[0], target)
    if info.animated:
        return _timeline(src) == _timeline(outs[0])
    im = Image.open(src)
    pages = [im] if fmt == "jpg" else ImageSequence.Iterator(im)
    if target == "pdf":
        pdf = pypdf.PdfReader(outs[0])
        found = (p.images[0].image for p in pdf.pages)
        count = len(pdf.pages)
        if fmt == "jpg":  # stored untouched, with the rotation noted on the page
            raw = Image.open(src)
            return count == 1 and raw.convert("RGB").tobytes() == next(found).convert("RGB").tobytes()
    elif len(outs) > 1:
        found, count = (Image.open(o) for o in outs), len(outs)
    else:
        result = Image.open(outs[0])
        found, count = ImageSequence.Iterator(result), getattr(result, "n_frames", 1)
    if target == "gif":
        return count == 1 and _visible(
            ImageOps.exif_transpose(im)) == _visible(result)
    return count == info.frames and all(
        _pixels(a) == _pixels(b) for a, b in zip(pages, found, strict=True))
