"""Audio and video through FFmpeg.

Lossless here means one of two things: a stream is copied across untouched, or
sound is re-packed by a codec that returns the same samples.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..core import ConversionError, Target, have, on_progress, run
from ..formats import FORMATS

AUDIO = tuple(f for f, v in FORMATS.items() if v.family == "audio")
VIDEO = tuple(f for f, v in FORMATS.items() if v.family == "video")

AAC_LIKE = {"aac", "mp3", "ac3", "eac3", "alac"}
# What each container can carry as it is: video, audio, subtitles.
CARRIES = {
    "mp4": ({"h264", "hevc", "av1", "vp9", "mpeg4", "mpeg2video"}, AAC_LIKE | {"opus", "flac"}, {"mov_text"}),
    "mkv": ({"h264", "hevc", "av1", "vp8", "vp9", "mpeg4", "mpeg2video", "mpeg1video", "theora", "prores",
             "ffv1", "mjpeg", "msmpeg4v3", "msmpeg4v2", "wmv2", "wmv3", "vc1", "h263", "flv1", "huffyuv",
             "utvideo", "dnxhd", "dvvideo"},
            AAC_LIKE | {"opus", "vorbis", "flac", "dts", "truehd", "mp2", "wavpack", "wmav2", "pcm_s16le",
                        "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "pcm_s16be", "pcm_s24be"},
            {"subrip", "ass", "webvtt", "hdmv_pgs_subtitle", "dvd_subtitle"}),
    "mov": ({"h264", "hevc", "mpeg4", "prores", "dnxhd", "mjpeg", "dvvideo"},
            {"aac", "mp3", "alac", "ac3", "pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be", "pcm_f32le"},
            {"mov_text"}),
    "webm": ({"vp8", "vp9", "av1"}, {"opus", "vorbis"}, {"webvtt"}),
}
AUDIO_CARRIES = {
    "m4a": {"aac", "alac"}, "mka": CARRIES["mkv"][1], "ogg": {"vorbis"},
    "opus": {"opus"}, "mp3": {"mp3"}, "ac3": {"ac3"}, "flac": {"flac"},
}
LOSSY_AUDIO = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], "m4a": ["-c:a", "aac", "-b:a", "256k"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "8"], "opus": ["-c:a", "libopus", "-b:a", "192k"],
    "aac": ["-c:a", "aac", "-b:a", "256k"],
}
EXACT_AUDIO = ("flac", "wav", "wv", "m4a", "aiff")
MUXER = {"mkv": "matroska", "mka": "matroska", "m4a": "ipod", "aac": "adts", "ts": "mpegts"}
EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
LOSSY_VIDEO = {
    "mp4": ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-vf", EVEN,
            "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"],
    "mov": ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-vf", EVEN,
            "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"],
    "mkv": ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-c:a", "flac"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "20", "-b:v", "0", "-row-mt", "1", "-cpu-used", "3",
             "-pix_fmt", "yuv420p", "-c:a", "libopus", "-b:a", "192k"],
    "avi": ["-c:v", "mpeg4", "-q:v", "2", "-c:a", "libmp3lame", "-b:a", "320k"],
}


AV1 = ["-c:v", "libsvtav1", "-crf", "18", "-preset", "6", "-pix_fmt", "yuv420p10le", "-c:a", "libopus", "-b:a", "192k"]


@lru_cache(maxsize=None)
def _has_encoder(name: str) -> bool:
    return f" {name} ".encode() in run(["ffmpeg", "-hide_banner", "-encoders"], timeout=60)


def _lossy_video(t: str) -> list[str]:
    if t == "webm" and not _has_encoder("libvpx-vp9"):
        return AV1
    return LOSSY_VIDEO[t]


@dataclass
class Media:
    video: list[dict] = field(default_factory=list)
    audio: list[dict] = field(default_factory=list)
    subs: list[dict] = field(default_factory=list)
    cover: bool = False
    data: bool = False
    seconds: float = 0


def probe(path: Path) -> Media:
    try:
        raw = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path], timeout=120)
    except ConversionError as e:
        raise ConversionError("This audio or video file is damaged or incomplete.") from e
    facts, m = json.loads(raw), Media()
    try:
        m.seconds = float(facts["format"]["duration"])
    except (KeyError, ValueError):
        pass   # some files don't say
    for s in facts.get("streams", []):
        kind = s.get("codec_type")
        if kind == "video" and s.get("disposition", {}).get("attached_pic"):
            m.cover = True
        elif kind in ("video", "audio"):
            getattr(m, kind).append(s)
        elif kind == "subtitle":
            m.subs.append(s)
        else:
            m.data = True
    return m


def _bits(stream: dict) -> int:
    """Bits per sample if the sound is whole numbers, 0 if it decodes to decimals."""
    fmt = stream.get("sample_fmt", "").rstrip("p")
    if fmt == "u8":
        return 8
    if fmt == "s16":
        return 16
    if fmt == "s32":
        return int(stream.get("bits_per_raw_sample") or 0) or 32
    return 0


def _is_float(stream: dict) -> bool:
    return stream.get("sample_fmt", "").rstrip("p") == "flt"


def _exact_codec(stream: dict, t: str) -> list[str] | None:
    """The codec that holds this sound exactly in format t, if there is one."""
    bits, channels = _bits(stream), int(stream.get("channels", 2))
    # DSD isn't samples in this sense, and MP2 is decoded with rounding.
    if stream["codec_name"].startswith("dsd") or stream["codec_name"] == "mp2":
        return None
    if t == "wav":
        codec = {8: "pcm_u8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}.get(bits)
        codec = codec or ("pcm_f32le" if _is_float(stream) else None)
        return codec and ["-c:a", codec, "-rf64", "auto"]
    if t == "aiff":
        codec = {16: "pcm_s16be", 24: "pcm_s24be", 32: "pcm_s32be"}.get(bits)
        return codec and ["-c:a", codec, "-write_id3v2", "1"]
    if t == "wv":
        fmt = {8: "u8p", 16: "s16p", 24: "s32p", 32: "s32p"}.get(bits)
        fmt = fmt or ("fltp" if _is_float(stream) else None)
        return fmt and ["-c:a", "wavpack", "-sample_fmt", fmt, "-frame_size", "4096"]
    if t in ("flac", "m4a") and bits in (8, 16, 24) and channels <= 8:
        deep = bits == 24
        if t == "flac":
            return ["-c:a", "flac", "-sample_fmt", "s32" if deep else "s16"] + (
                ["-bits_per_raw_sample", "24"] if deep else [])
        return ["-c:a", "alac", "-sample_fmt", "s32p" if deep else "s16p"] + (
            ["-bits_per_raw_sample", "24"] if deep else [])
    return None


# --- plans -------------------------------------------------------------------

def _audio_plan(m: Media, t: str) -> tuple[bool, str, list[str]] | None:
    """(lossless, note, ffmpeg options) for a sound file."""
    stream = m.audio[0]
    codec = stream["codec_name"]
    art = ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    holds_art = m.cover and t in ("flac", "m4a", "mp3")
    extra = art if holds_art else []
    tail = "; the cover picture isn't kept" if m.cover and not holds_art else ""
    if t == "aac" and codec == "aac":
        return False, "Sound copied as it is, but a sliver of silence is added at the start", ["-c:a", "copy"]
    if codec in AUDIO_CARRIES.get(t, ()):
        return True, "Sound copied untouched" + tail, ["-c:a", "copy", *extra]
    if t in EXACT_AUDIO and (options := _exact_codec(stream, t)):
        return True, "Every sample kept" + tail, [*options, *extra]
    if t in LOSSY_AUDIO:
        return False, f"{FORMATS[t].label} discards some detail" + tail, [*LOSSY_AUDIO[t], *extra]
    if t in ("flac", "aiff", "wav"):
        fmt = {"flac": ["-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24"],
               "aiff": ["-c:a", "pcm_s24be"], "wav": ["-c:a", "pcm_s24le"]}[t]
        return False, "Rounded to 24-bit, which can't be heard" + tail, [*fmt, *extra]
    return None


def _copy_plan(m: Media, t: str) -> tuple[bool, str, list[str]] | None:
    """Move every stream across untouched, or None if the container can't."""
    video, audio, subs = CARRIES[t]
    if any(s["codec_name"] not in video for s in m.video):
        return None
    if any(s["codec_name"] not in subs for s in m.subs):
        return None
    options = ["-map", "0:v", "-map", "0:a?", "-map", "0:s?", "-c", "copy"]
    exact = False
    for n, s in enumerate(m.audio):
        if s["codec_name"] in audio:
            continue
        repack = _exact_codec(s, "m4a") if t in ("mp4", "mov") else None
        if repack is None:
            return None
        exact = True
        options += [f"-c:a:{n}", repack[1], f"-sample_fmt:a:{n}", repack[3]]
        if len(repack) > 4:
            options += [f"-bits_per_raw_sample:a:{n}", "24"]
    if t in ("mp4", "mov"):
        options += ["-movflags", "+faststart"]
        if m.video[0]["codec_name"] == "hevc":
            options += ["-tag:v", "hvc1"]
    note = "Picture copied untouched, every sound sample kept" if exact else "Picture and sound copied untouched"
    if m.data:
        note += "; the camera's timecode or data track isn't kept"
    return True, note, options


def _plan(m: Media, fmt: str, t: str) -> tuple[bool, str, list[str]] | None:
    if fmt == "gif":
        if t not in LOSSY_VIDEO:
            return None
        return False, "Colours are compressed as video", _lossy_video(t)
    if t in ("jpg", "png"):
        return None
    if not m.video:
        if t in VIDEO or not m.audio:
            return None
        return _audio_plan(m, t)
    if t == "gif":
        return False, "256 colours, no sound, smaller size", []
    if t in CARRIES and (plan := _copy_plan(m, t)):
        return plan
    if t in LOSSY_VIDEO:
        note = "Video is compressed again at high quality"
        if m.subs:
            note += "; subtitles are dropped"
        return False, note, ["-map", "0:v:0", "-map", "0:a?", *_lossy_video(t)]
    if t in ("mp3", "m4a", "flac", "wav", "opus") and m.audio:
        _, note, options = _audio_plan(Media(audio=m.audio), t)
        return False, "Sound only, the picture is dropped", ["-map", "0:a:0", *options]
    return None


AUDIO_TARGETS = ("flac", "wav", "wv", "m4a", "aiff", "mka", "mp3", "ogg", "opus", "aac")
VIDEO_TARGETS = ("mp4", "mkv", "mov", "webm", "avi", "gif", "mp3", "m4a", "flac", "wav", "opus")


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt not in (*AUDIO, *VIDEO, "gif") or not have("ffmpeg"):
        return []
    m = probe(path)
    if not m.video and not m.audio:
        raise ConversionError("No sound or picture was found in this file.")
    out = []
    for t in dict.fromkeys(VIDEO_TARGETS if m.video else AUDIO_TARGETS):
        if t != fmt and (plan := _plan(m, fmt, t)):
            out.append(Target(t, plan[0], plan[1]))
    return out


def _ffmpeg(outdir: Path, seconds: float, cmd: list) -> None:
    """Run FFmpeg, and pass on how far along it is to whoever wants to know."""
    tell = on_progress.get()
    if not tell or not seconds:
        run(cmd)
        return
    log = outdir / "progress.txt"

    def tick():
        try:
            times = [line for line in log.read_text("ascii", "replace").splitlines() if line.startswith("out_time_us=")]
            tell(min(1, max(0, int(times[-1][12:]) / 1e6 / seconds)))
        except (OSError, ValueError, IndexError):
            pass   # nothing written yet
    run([cmd[0], "-progress", log.name, *cmd[1:]], cwd=outdir, tick=tick)
    log.unlink(missing_ok=True)


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    src, outdir = src.resolve(), outdir.resolve()
    m = probe(src)
    plan = _plan(m, fmt, target)
    if plan is None:
        raise ConversionError(f"This file can't become {FORMATS[target].label}.")
    _, _, options = plan
    out = outdir / f"out.{target}"
    # Discs and old AVIs leave out some timestamps, which other containers need.
    base = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-fflags", "+genpts", "-i", src]
    if target == "gif":
        _ffmpeg(outdir, m.seconds, [*base, "-an", "-filter_complex",
             "fps=15,scale='min(720,iw)':-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse",
             out])
        return [out]
    if not m.video:
        options = ["-map", "0:a:0", *options]
    muxer = ["-f", MUXER[target]] if target in MUXER else []
    _ffmpeg(outdir, m.seconds, [*base, *options, "-map_metadata", "0", *muxer, out])
    return [out]


# --- checking ----------------------------------------------------------------

NOTHING = hashlib.sha256().hexdigest()


def _hashes(path: Path, args: list[str]) -> list[str]:
    text = run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, *args, "-f", "streamhash", "-"]).decode()
    # The hash comes last, with "SHA256=" before it in older versions.
    hashes = [line.rpartition(",")[2].strip().lower().removeprefix("sha256=") for line in text.splitlines()
              if line and not line.startswith("#")]
    if not hashes or NOTHING in hashes:
        raise ConversionError("There is no sound or picture in this file to compare.")
    return hashes


def _same_stream(a: Path, b: Path, spec: str, stream: dict) -> bool:
    packets = ["-map", f"0:{spec}", "-c", "copy"]
    if _hashes(a, packets) == _hashes(b, packets):
        return True
    # Containers wrap the same data differently, so compare what it plays back as.
    if spec.startswith("v"):
        decoded = ["-map", f"0:{spec}", "-fps_mode", "passthrough"]
        return _hashes(a, decoded) == _hashes(b, decoded)
    codec = "pcm_s32le" if _bits(stream) else "pcm_f32le"
    decoded = ["-map", f"0:{spec}", "-c:a", codec]
    return _hashes(a, decoded) == _hashes(b, decoded)


def _shape(m: Media) -> tuple:
    def turn(s):
        return sum(int(d.get("rotation", 0)) for d in s.get("side_data_list", [])) % 360
    return ([(s["width"], s["height"], turn(s)) for s in m.video],
            [(s["sample_rate"], s["channels"]) for s in m.audio], len(m.subs))


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    a, b = probe(src), probe(outs[0])
    if _shape(a) != _shape(b):
        return False
    return all(_same_stream(src, outs[0], f"{kind[0]}:{n}", s)
               for kind in ("video", "audio") for n, s in enumerate(getattr(a, kind)))
