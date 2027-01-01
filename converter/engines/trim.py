"""Keeps one part of a video or sound.

Sound can be cut anywhere without loss. Video can only start without loss where
the file holds a whole picture, which is every few seconds; the frames between
are only notes on what changed. `cut_point` finds the nearest such place.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path

from ..core import ConversionError, have, run
from ..formats import FORMATS
from . import av
from .compress import _ffmpeg, _seconds

MUXER = {"mkv": "matroska", "mka": "matroska", "m4a": "ipod", "aac": "adts", "ts": "mpegts", "mpg": "vob", "wmv": "asf", "wma": "asf",
         "3gp": "3gp", "ogv": "ogg"}
SHORTEST = 0.1


@dataclass
class Facts:
    seconds: float
    video: bool
    anywhere: bool            # can start at any moment without loss


def look(path: Path, fmt: str) -> Facts:
    if FORMATS[fmt].family not in ("video", "audio"):
        raise ConversionError("Only videos and sound can be trimmed.")
    if not have("ffmpeg"):
        raise ConversionError("FFmpeg is missing. Install File Converter again.")
    m = av.probe(path)
    seconds = _seconds(path, path.parent)
    if not (m.video or m.audio) or seconds < SHORTEST * 2:
        raise ConversionError("This is too short to trim.")
    return Facts(seconds, bool(m.video), not m.video)


def _begins(path: Path) -> float:
    """Some files don't start counting at zero."""
    raw = json.loads(run(["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "json", path], timeout=120))
    return float(raw.get("format", {}).get("start_time") or 0)


def cut_point(path: Path, start: float) -> float:
    """The last moment up to `start` where a copied video can begin."""
    return _whole_picture(path, start)[0]


def _whole_picture(path: Path, start: float) -> tuple[float, str]:
    """That moment, and a fingerprint of the picture there."""
    if start <= 0:
        return 0, ""
    zero = _begins(path)
    for window in (3, 15, 60, 600):
        lines = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time,flags,data_hash", "-show_data_hash", "sha256",
                     "-of", "csv=p=0", "-read_intervals", f"{max(0, zero + start - window):.3f}%{zero + start + 0.5:.3f}", path], timeout=300).decode()
        found = []
        for line in lines.splitlines():
            shown, stored, flags, mark = (line.split(",") + ["", "", ""])[:4]
            time = stored if shown == "N/A" else shown   # some AVI files only have the second
            if "K" in flags and time != "N/A" and float(time) - zero <= start + 0.001:
                found.append((float(time) - zero, mark.lower().removeprefix("sha256:")))
        if found:
            at, mark = max(found)
            return max(0, at), mark
        if window > start:
            break
    return 0, ""


def _streams(path: Path, video: bool) -> list[str]:
    m = av.probe(path)
    return [a for s in (m.video[:1] + m.audio + m.subs if video else m.audio[:1]) for a in ("-map", f"0:{s['index']}")]


def cut(src: Path, fmt: str, f: Facts, start: float, end: float, exact: bool, outdir: Path, tell=lambda share: None) -> tuple[Path, str, str, str]:
    """Returns the file, its format, whether it's lossless, changed or lossy, and a note."""
    start, end = max(0, start), min(end, f.seconds)
    if end - start < SHORTEST:
        raise ConversionError("There’s nothing between that start and end.")
    if not f.video:
        return _sound(src, fmt, start, end, outdir, tell)
    if not exact:
        kind = fmt if fmt in ("mkv", "mov") else "mp4"
        out = outdir / f"out.{kind}"
        _ffmpeg(outdir, end - start, tell, 0, 1, "-ss", f"{start:.3f}", "-i", src, "-t", f"{end - start:.3f}",
                "-map", "0:v:0", "-map", "0:a?", *av.LOSSY_VIDEO[kind], "-map_metadata", "0", out)
        return out, kind, "lossy", "Cut to the split second and compressed again at high quality"
    at, mark = _whole_picture(src, start)
    out = outdir / f"out.{FORMATS[fmt].ext}"
    place = []
    try:
        # Aimed a hair late, so that rounding can't land on the whole picture before. With some
        # formats FFmpeg aims early itself, so look at where the result begins.
        for late in [s for s in (0.002, 0.135, 0.3, 0.7, 1.2, 2) if s < end - at] if at else (0,):
            place = ["-ss", f"{at + late:.6f}"] if at else []
            _ffmpeg(outdir, end - at, tell, 0, 1, *place, "-i", src, "-t", f"{end - at - late:.3f}", *_streams(src, True), "-c", "copy",
                    "-avoid_negative_ts", "make_zero", "-map_metadata", "0", *_muxer(fmt), out)
            if not at or _packets(out, "v:0", length=["-frames:v", "1"])[:1] == [mark]:
                break
        else:
            at = max(0, end - _seconds(out))
    except ConversionError as e:
        raise ConversionError("This video can’t be cut as an exact copy. Choose “To the split second” instead.") from e
    good = _same_packets(src, out, _from(at - 3), end - at + 6, scraps=fmt in ("mpg", "ts"))
    early = start - at
    note = "Picture and sound copied untouched" + (f"; starts {early:.1f} seconds early" if early >= 0.1 else "")
    return out, fmt, "lossless" if good else "changed", note if good else "This didn’t pass the lossless check. Keep your original"


def _muxer(fmt: str) -> list[str]:
    return ["-f", MUXER[fmt]] if fmt in MUXER else ["-movflags", "+faststart"] if fmt in ("mp4", "mov") else []


def _sound(src: Path, fmt: str, start: float, end: float, outdir: Path, tell) -> tuple:
    m = av.probe(src)
    stream, out = m.audio[0], outdir / f"out.{FORMATS[fmt].ext}"
    place, length = ["-ss", f"{start:.3f}"], ["-t", f"{end - start:.3f}"]
    # Sound that is stored sample by sample is packed again, which allows any moment and changes nothing.
    whole = fmt in av.EXACT_AUDIO and stream["codec_name"].startswith(("pcm", "flac", "alac", "wavpack"))
    codec = av._exact_codec(stream, fmt) if whole else ["-c:a", "copy"]
    if codec is None:
        codec, whole = ["-c:a", "copy"], False
    art = ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"] if m.cover and fmt in ("flac", "m4a", "mp3") else []
    muxer = ["-f", MUXER[fmt]] if fmt in MUXER else []
    _ffmpeg(outdir, end - start, tell, 0, 1, *place, "-i", src, *length, "-map", "0:a:0", *codec, *art, "-map_metadata", "0", *muxer, out)
    if whole:
        plain = ["-map", "0:a:0", "-c:a", "pcm_s32le" if av._bits(stream) else "pcm_f32le", "-f", "hash", "-"]
        good = (run(["ffmpeg", "-v", "error", "-nostdin", *place, "-i", src, *length, *plain])
                == run(["ffmpeg", "-v", "error", "-nostdin", "-i", out, *plain]))
    else:
        good = _same_packets(src, out, _from(start - 1), end - start + 2, video=False)
    note = ("Every sample kept" if whole else "Sound copied untouched") if good else "This didn’t pass the lossless check. Keep your original"
    return out, fmt, "lossless" if good else "changed", note


def _from(at: float) -> list[str]:
    """Asking for moment zero can skip the first piece, so don't ask."""
    return ["-ss", f"{at:.3f}"] if at > 0 else []


def _packets(path: Path, kind: str, place=(), length=()) -> list[str]:
    text = run(["ffmpeg", "-v", "error", "-nostdin", *place, "-i", path, *length, "-map", f"0:{kind}", "-c", "copy", "-f", "framehash", "-"]).decode()
    return [line.split(",")[5].strip() for line in text.splitlines() if line and not line.startswith("#")]


def _same_packets(src: Path, out: Path, place: list[str], seconds: float, video: bool = True, scraps: bool = False) -> bool:
    """Is every piece of the result found in the original, in the same order and without gaps?"""
    m = av.probe(out)
    kinds = (["v:0"] if video else []) + [f"a:{n}" for n in range(len(m.audio))]
    for kind in kinds:
        new = _packets(out, kind)
        old = _packets(src, kind, place, ["-t", f"{seconds + 3:.3f}"])
        # MPEG files aren't divided by sound packet, so a cut leaves the tail of one at the start.
        # That tail can be read as two or three pieces if its bytes happen to look like a beginning.
        if scraps and kind.startswith("a"):
            known = set(old)
            new = new[next((n for n, piece in enumerate(new[:4]) if piece in known), 0):]
        if not new or not any(old[n:n + len(new)] == new for n, first in enumerate(old) if first == new[0]):
            return False
    return True


# --- pictures to cut by ------------------------------------------------------

def _inline(data: bytes, kind: str) -> str:
    return f"data:image/{kind};base64," + base64.b64encode(data).decode()


def frame(path: Path, at: float, height: int = 480) -> str:
    """The picture at one moment, for videos the window can't play."""
    data = run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0, at):.3f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                "-vf", f"scale=-2:'min({height},ih)'", "-pix_fmt", "yuvj420p", "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "-"], timeout=60)
    return _inline(data, "jpeg") if data else ""


def strip(path: Path, f: Facts, pieces: int = 12) -> list[str]:
    """What the timeline shows: pictures along the video, or one drawing of the sound."""
    if f.video:
        return [frame(path, f.seconds * (n + 0.5) / pieces, 72) for n in range(pieces)]
    data = run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-filter_complex",
                "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=1200x112:colors=#8b8b93:scale=sqrt", "-frames:v", "1",
                "-c:v", "png", "-f", "image2pipe", "-"], timeout=600)
    return [_inline(data, "png")]
