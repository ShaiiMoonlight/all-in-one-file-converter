"""Makes a video, sound or picture fit under a size.

Anything that can fit without losing something is done that way. Otherwise the
size decides how much detail there is room for, and the shape follows from it.
"""
from __future__ import annotations

import io
import json
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from ..core import Cancelled, ConversionError, cancel_event, have, run
from ..formats import FORMATS
from . import av, images

SOUND_STEPS = (320, 256, 192, 160, 128, 112, 96, 80, 64, 56, 48, 40, 32, 24)   # kilobits a second
HEIGHTS = (2160, 1440, 1080, 720, 540, 480, 360, 240)
GOOD, POOR = 0.05, 0.02   # bits for each dot of each frame: looks fine, only just watchable
ROOM = 0.96               # leaves space for what isn't picture or sound
EXACT_PICTURES = ("bmp", "tiff", "ppm", "tga", "png")
QUALITY = (60, 92)        # below this a smaller picture looks better than a rougher one


@dataclass
class Facts:
    kind: str                 # video, sound or picture
    format: str
    size: int                 # bytes
    seconds: float = 0
    width: int = 0
    height: int = 0
    fps: float = 0
    sound: int = 0            # kilobits a second, 0 when there is none
    other: bool = False       # more sound tracks, subtitles or a cover that won't come along


@dataclass
class Plan:
    fits: bool
    text: str
    height: int = 0           # the shorter side
    fps: float = 0
    video: float = 0          # bits a second
    sound: int = 0            # kilobits a second


def _rate(text: str) -> float:
    top, _, bottom = (text or "0").partition("/")
    return float(top) / float(bottom or 1) if float(bottom or 1) else 0


def _seconds(path: Path, outdir: Path | None = None) -> float:
    raw = json.loads(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path], timeout=120))
    seconds = float(raw.get("format", {}).get("duration") or 0)
    if seconds or outdir is None:
        return seconds
    # Recordings made in a browser don't say how long they are until they are repacked.
    again = outdir / "length.mkv"
    try:
        run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy", again])
        return _seconds(again)
    finally:
        again.unlink(missing_ok=True)


def look(path: Path, fmt: str) -> Facts:
    """What there is to work with. Raises ConversionError if it can't be compressed."""
    family, size = FORMATS[fmt].family, path.stat().st_size
    moving = False
    if family == "image" and fmt != "svg":
        info = None if fmt in images.MAGICK_ONLY else images.inspect(path, fmt)
        moving = bool(info and info.animated)
        if info and info.frames > 1 and fmt == "tiff":
            raise ConversionError("This picture has several pages. Convert it to PDF or single pictures first.")
        if moving and fmt not in ("gif", "png"):
            raise ConversionError(f"Moving {FORMATS[fmt].label} pictures can’t be compressed yet.")
        if not moving:
            return Facts("picture", fmt, size, width=info.size[0] if info else 0, height=info.size[1] if info else 0)
    if fmt == "pdf":
        raise ConversionError("PDFs are made smaller on the PDF page.")
    if family not in ("video", "audio") and not moving:
        raise ConversionError("Only videos, sound and pictures can be compressed.")
    if not have("ffmpeg"):
        raise ConversionError("FFmpeg is missing. Install File Converter again.")
    m = av.probe(path)
    seconds = _seconds(path, path.parent)
    if not (m.video or m.audio) or seconds <= 0:
        raise ConversionError("No sound or picture was found in this file.")
    sound = 0
    if m.audio:
        sound = int(int(m.audio[0].get("bit_rate") or 0) / 1000) or 320
    if not m.video:
        return Facts("sound", fmt, size, seconds, sound=min(sound, math.ceil(size * 8 / seconds / 1000)), other=m.cover)
    v = m.video[0]
    fps = _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")) or 25
    return Facts("video", fmt, size, seconds, v["width"], v["height"], min(fps, 240), sound,
                 other=len(m.audio) > 1 or bool(m.subs))


# --- what will fit -----------------------------------------------------------

def nice(size: float) -> str:
    """Rounded up, for telling someone the least that would do."""
    mb = size / 1e6
    step = 0.1 if mb < 10 else 1
    return f"{math.ceil(mb / step) * step:.{1 if mb < 10 else 0}f}".removesuffix(".0") + " MB"


def _length(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return f"{max(1, round(seconds))}-second"
    return f"{minutes}-minute" if minutes < 90 else f"{seconds / 3600:.1f}".removesuffix(".0") + "-hour"


def _dots(f: Facts, short: int) -> float:
    return f.width * f.height * (short / min(f.width, f.height)) ** 2


def plan(f: Facts, limit: float) -> Plan:
    if f.kind == "picture":
        return Plan(True, "Kept exact if that fits, otherwise as sharp as the size allows" if f.format in EXACT_PICTURES
                    else "As sharp as the size allows")
    rate = limit * 8 * ROOM / f.seconds
    if f.kind == "sound":
        step = next((s for s in SOUND_STEPS if s * 1000 <= rate and s <= max(f.sound, 24)), 0)
        if not step:
            least = SOUND_STEPS[-1] * 1000 * f.seconds / 8 / ROOM
            return Plan(False, f"Too long for that size. A {_length(f.seconds)} recording needs at least {nice(least)}.")
        words = ("Hard to tell from the original" if step >= 160 else "Good for listening" if step >= 96
                 else "Clear for speech, thin for music" if step >= 48 else "Speech only, a bit muffled")
        return Plan(True, words, sound=step)

    short = min(f.width, f.height)
    sound = 0
    if f.sound:
        sound = next((s for s in (160, 128, 96, 64, 48) if s * 1000 <= rate * 0.15 and s <= max(f.sound, 48)), 32)
    video = rate - sound * 1000
    sizes = [short, *(h for h in HEIGHTS if h < short)]
    speeds = [f.fps, f.fps / 2] if f.fps > 31 else [f.fps]
    for h in sizes:
        for fps in speeds:
            if video >= GOOD * _dots(f, h) * fps:
                return Plan(True, _change(f, h, fps), h, fps, video, sound)
    h, fps = sizes[-1], speeds[-1]
    worst = POOR * _dots(f, h) * fps
    if video >= worst:
        return Plan(True, _change(f, h, fps) + ", and it will look rough", h, fps, video, sound)
    least = (worst + (32000 if f.sound else 0)) * f.seconds / 8 / ROOM
    return Plan(False, f"Too long for that size. A {_length(f.seconds)} video needs at least {nice(least)}.")


def _change(f: Facts, short: int, fps: float, done: bool = False) -> str:
    now = min(f.width, f.height)
    text = (f"{'Still' if done else 'Stays'} {now}p" if short == now else
            f"{now}p {'became' if done else 'becomes'} {short}p")
    return text if fps == f.fps else f"{text}, {fps:.0f} frames a second instead of {f.fps:.0f}"


# --- making it fit -----------------------------------------------------------

def shrink(src: Path, f: Facts, limit: float, outdir: Path, tell=lambda share: None) -> tuple[Path, str, str, str]:
    """Returns the file, its format, whether it's lossless or lossy, and a note."""
    p = plan(f, limit)
    if not p.fits:
        raise ConversionError(p.text)
    make = {"video": _video, "sound": _sound, "picture": _picture}[f.kind]
    out = make(src, f, p, limit, outdir, tell)
    if out[0].stat().st_size > limit:
        raise ConversionError(f"This couldn’t be brought under {nice(limit)}. Try a larger size.")
    return out


def _ffmpeg(outdir: Path, seconds: float, tell, start: float, end: float, *args) -> None:
    log = outdir / "progress.txt"

    def tick():
        try:
            times = [line for line in log.read_text("ascii", "replace").splitlines() if line.startswith("out_time_us=")]
            tell(start + (end - start) * min(1, max(0, int(times[-1][12:]) / 1e6 / seconds)))
        except (OSError, ValueError, IndexError):
            pass   # nothing written yet
    log.unlink(missing_ok=True)
    run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-progress", log.name, *args], cwd=outdir, tick=tick)


def _video(src: Path, f: Facts, p: Plan, limit: float, outdir: Path, tell) -> tuple:
    out, now = outdir / "out.mp4", min(f.width, f.height)
    # The shorter side is what counts, whichever way up the video is.
    scale = (av.EVEN if p.height == now else
             f"scale='if(gt(iw,ih),-2,{p.height})':'if(gt(iw,ih),{p.height},-2)':flags=lanczos")
    filters = ([f"fps={p.fps:.4f}"] if p.fps != f.fps else []) + [scale]
    picture = ["-map", "0:v:0", "-vf", ",".join(filters), "-fps_mode", "vfr", "-c:v", "libx264", "-preset", "medium",
               "-pix_fmt", "yuv420p", "-passlogfile", "pass"]
    sound = ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{p.sound}k", "-ac", "1" if p.sound <= 48 else "2"] if p.sound else ["-an"]
    source = ["-fflags", "+genpts", "-i", src]
    rate = p.video
    _ffmpeg(outdir, f.seconds, tell, 0, 0.35, *source, *picture, "-b:v", int(rate), "-pass", "1", "-an", "-f", "null", "-")
    for _ in range(5):
        _ffmpeg(outdir, f.seconds, tell, 0.35, 1, *source, *picture, "-b:v", int(rate), "-pass", "2", *sound,
                "-map_metadata", "0", "-movflags", "+faststart", out)
        size = out.stat().st_size
        if size <= limit:
            break
        rate *= limit / size * 0.96
    note = _change(f, p.height, p.fps, True)
    return out, "mp4", "lossy", note + ("; only the first sound track is kept, without subtitles" if f.other else "")


def _exact(src: Path, fmt: str, engine, target: str, limit: float, outdir: Path) -> Path | None:
    """The same file in a tighter lossless format, if that is small enough and really is the same."""
    if fmt == target or not any(t.id == target and t.lossless for t in engine.targets(src, fmt)):
        return None
    folder = outdir / target
    folder.mkdir()
    out, = engine.convert(src, fmt, target, folder)
    return out if out.stat().st_size <= limit and engine.verify(src, fmt, target, [out]) else None


def _sound(src: Path, f: Facts, p: Plan, limit: float, outdir: Path, tell) -> tuple:
    if f.size * 0.3 < limit and (out := _exact(src, f.format, av, "flac", limit, outdir)):
        return out, "flac", "lossless", "Every sample kept"
    kind = "mp3" if f.format == "mp3" else "m4a"
    out = outdir / f"out.{kind}"
    for step in [s for s in SOUND_STEPS if s <= p.sound]:
        options = ["-ac", "1"] if step <= 64 else ["-ac", "2"]
        options += ["-ar", "24000"] if step <= 40 else ["-ar", "44100"] if step <= 80 else []
        _ffmpeg(outdir, f.seconds, tell, 0, 1, "-i", src, "-map", "0:a:0", "-c:a", "libmp3lame" if kind == "mp3" else "aac",
                "-b:a", f"{step}k", *options, "-map_metadata", "0", *(["-f", "ipod"] if kind == "m4a" else []), out)
        if out.stat().st_size <= limit:
            break
    return out, kind, "lossy", f"{plan(f, limit).text}" + ("; the cover picture isn’t kept" if f.other else "")


def _picture(src: Path, f: Facts, p: Plan, limit: float, outdir: Path, tell) -> tuple:
    if f.format in EXACT_PICTURES:
        packed = src if f.format == "png" else outdir / "png" / "out.png"
        if out := _exact(src, f.format, images, "png", limit, outdir):
            return out, "png", "lossless", "Every pixel kept"
        if packed.exists() and packed.stat().st_size * 0.6 < limit and (
                out := _exact(src, f.format, images, "webp", limit, outdir)):
            return out, "webp", "lossless", "Every pixel kept"
    if f.format in images.MAGICK_ONLY or images.inspect(src, f.format).deep:
        src = images._to_8bit(src, outdir)
    im = images._open(src)
    kind = "webp" if im.has_transparency_data else "jpg"
    im, meta = images._prepare(im, kind)
    if len(meta.get("exif", b"")) > limit / 10:
        del meta["exif"]
    full, stop = im.size, cancel_event.get()
    largest = 16383 if kind == "webp" else 65535
    share = min(1.0, largest / max(full))

    def packed_at(picture: Image.Image, quality: int) -> bytes:
        if stop and stop.is_set():
            raise Cancelled
        held = io.BytesIO()
        extra = {"optimize": True, "progressive": True} if kind == "jpg" else {}
        picture.save(held, images.SAVE_AS.get(kind, kind.upper()), quality=quality, **extra, **meta)
        return held.getvalue()

    while True:
        size = tuple(max(1, round(side * share)) for side in full)
        picture = im if size == full else im.resize(size, Image.Resampling.LANCZOS)
        low, high = QUALITY
        best = packed_at(picture, low)
        if len(best) <= limit:
            break
        if max(size) <= 64:
            raise ConversionError(f"This couldn’t be brought under {nice(limit)}. Try a larger size.")
        share *= min(0.92, max(0.3, math.sqrt(limit / len(best))))
    while low < high:   # the best quality that still fits
        middle = (low + high + 1) // 2
        data = packed_at(picture, middle)
        if len(data) <= limit:
            low, best = middle, data
        else:
            high = middle - 1
    out = outdir / f"out.{kind}"
    out.write_bytes(best)
    note = "Full size kept" if size == full else f"{full[0]} × {full[1]} became {size[0]} × {size[1]}"
    return out, kind, "lossy", note
