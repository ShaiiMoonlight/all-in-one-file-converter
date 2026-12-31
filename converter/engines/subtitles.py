"""SRT, WebVTT and ASS subtitles."""
from __future__ import annotations

import html
import re
from pathlib import Path

from ..core import ConversionError, Target, have, read_text, run

TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})"
CUE = re.compile(rf"^\s*{TIME}\s*-->\s*{TIME}[ \t]*(.*)$")
SHARED_TAG = re.compile(r"</?[biu]>")


def _ms(h, m, s, ms) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def parse(path: Path, fmt: str):
    """Return (cues, extras): cues are (start, end, text); extras is what only VTT has."""
    lines = read_text(path).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues, extras, i = [], False, 0
    previous = ""
    while i < len(lines):
        m = CUE.match(lines[i])
        if not m:
            if fmt == "vtt" and re.match(r"(NOTE|STYLE|REGION)\b", lines[i]):
                extras = True
            if lines[i].strip():
                previous = lines[i].strip()
            i += 1
            continue
        g = m.groups()
        if g[8].strip() or (fmt == "vtt" and previous and not previous.isdigit()
                            and not previous.startswith("WEBVTT")):
            extras = True
        i += 1
        text = []
        while i < len(lines) and lines[i].strip():
            text.append(lines[i])
            i += 1
        body = "\n".join(text)
        if fmt == "vtt":
            body = html.unescape(body)
        cues.append((_ms(*g[:4]), _ms(*g[4:8]), body))
        previous = ""
    if not cues:
        raise ConversionError("No subtitle lines were found in this file.")
    return cues, extras


def _stamp(ms: int, sep: str) -> str:
    s, ms = divmod(ms, 1000)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}{sep}{ms:03}"


def _vtt_text(text: str) -> str:
    parts, pos = [], 0
    for m in SHARED_TAG.finditer(text):
        parts += [html.escape(text[pos:m.start()], quote=False), m.group()]
        pos = m.end()
    return "".join(parts) + html.escape(text[pos:], quote=False)


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt not in ("srt", "vtt", "ass"):
        return []
    out = []
    if fmt != "ass":
        cues, extras = parse(path, fmt)
        styled = any("<" in SHARED_TAG.sub("", c[2]) for c in cues)
        other = "vtt" if fmt == "srt" else "srt"
        if extras or styled:
            out.append(Target(other, False, "Positions, colours or notes may be dropped"))
        else:
            out.append(Target(other, True, "Every line and timing kept"))
        out.append(Target("txt", False, "Timings are dropped"))
        if have("ffmpeg"):
            out.append(Target("ass", False, "Timings are rounded to 1/100 second"))
    elif have("ffmpeg"):
        out += [Target(t, False, "Styling and positions are dropped") for t in ("srt", "vtt")]
    return out


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{target}"
    if "ass" in (fmt, target):
        run(["ffmpeg", "-v", "error", "-y", "-i", src, out], timeout=300)
        return [out]
    cues, _ = parse(src, fmt)
    if target == "txt":
        text = "\n".join(SHARED_TAG.sub("", c[2]) for c in cues) + "\n"
    elif target == "vtt":
        text = "WEBVTT\n\n" + "\n".join(
            f"{_stamp(a, '.')} --> {_stamp(b, '.')}\n{_vtt_text(t)}\n" for a, b, t in cues)
    else:
        text = "\n".join(f"{n}\n{_stamp(a, ',')} --> {_stamp(b, ',')}\n{t}\n"
                         for n, (a, b, t) in enumerate(cues, 1))
    out.write_bytes(text.encode("utf-8"))
    return [out]


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    return parse(src, fmt)[0] == parse(outs[0], target)[0]
