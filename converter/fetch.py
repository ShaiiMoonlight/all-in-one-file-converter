"""The process that talks to websites: python -m converter --fetch '{...}'

Given a request, it prints one JSON object per line. Running apart from the window
means it can be stopped at any moment and updated without a restart.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

LONGEST = 500   # entries taken from one playlist

# What sites answer, and what to tell the person. The first match wins.
PROBLEMS = [
    (r"\bDRM\b", "This video is copy-protected, so it can’t be downloaded.", False),
    (r"not a bot|captcha", "The site wants proof that you’re a person. Wait a while and try again. If it keeps happening, sign in to it "
     "with Firefox and turn on “Use my Firefox sign-ins” in Settings.", False),
    (r"log ?in|logged|sign ?in|cookies|registered users|authenticat|private (video|account|post)|age.restricted|confirm your age",
     "The site only shows this to people who are signed in. If you can see it in Firefox, turn on “Use my Firefox "
     "sign-ins” in Settings and try again.", False),
    (r"could not find .*(firefox|cookies)|cookies database|unsupported platform.*cookies",
     "Firefox’s sign-ins couldn’t be read. Check that Firefox is installed, or turn that setting off.", False),
    (r"available in your (country|location)|geo.?restrict|in your region", "The site doesn’t show this video in your country.", False),
    (r"unsupported url|no video|no media|no formats|there.s no|does not contain", "No video was found at this link.", True),
    (r"\b(404|410)\b|has been removed|unavailable|does not exist|not found|deleted", "This video isn’t there any more, or the link is wrong.", True),
    (r"\b429\b|too many requests|rate.?limit", "The site is refusing because of too many requests. Wait a while and try again.", False),
    (r"getaddrinfo|name resolution|unreachable|connection (refused|reset|aborted)|timed out|failed to resolve|tunnel connection",
     "Couldn’t reach the site. Check your internet connection and try again.", False),
    (r"no space left|disk full|errno 28", "The disk is full.", False),
]


def say(**message) -> None:
    # Straight to the pipe: a Windows program without a console has no print.
    data = (json.dumps(message) + "\n").encode()
    while data:
        data = data[os.write(1, data):]


def explain(error: str) -> dict:
    """`stale` marks failures that a newer downloader might fix."""
    error = re.sub(r"\x1b\[[\d;]*m", "", error).removeprefix("ERROR: ").strip()
    for pattern, text, stale in PROBLEMS:
        if re.search(pattern, error, re.I):
            return {"error": text, "stale": stale, "detail": error[:500]}
    return {"error": "This site wouldn’t hand over the video. It may have changed how it works.",
            "stale": True, "detail": error[:500]}


class Silent:
    """Keeps yt-dlp's own messages out of the pipe."""
    def debug(self, text): pass
    info = warning = error = debug


def options(ask: dict) -> dict:
    from .core import tool
    out = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": Silent(), "socket_timeout": 20,
           "noplaylist": True, "playlistend": LONGEST, "retries": 5, "fragment_retries": 5,
           "concurrent_fragment_downloads": 4, "cachedir": ask["cache"]}
    if ffmpeg := tool("ffmpeg"):
        out["ffmpeg_location"] = ffmpeg
    if deno := tool("deno"):
        out["js_runtimes"] = {"deno": {"path": deno}}
    if ask.get("firefox"):
        out["cookiesfrombrowser"] = ("firefox",)
    return out


# --- looking -----------------------------------------------------------------

def _heights(info: dict) -> list[int]:
    """The shorter side, which is what "1080p" means for tall videos too."""
    sides = {min(f["width"], f["height"]) if f.get("width") else f["height"]
             for f in info.get("formats") or [] if f.get("height") and f.get("vcodec") != "none"}
    return sorted(sides, reverse=True)


def _picture(ydl, info: dict) -> str:
    """A small copy, so the page itself never has to contact the site."""
    from PIL import Image
    choices = [t["url"] for t in info.get("thumbnails") or [] if t.get("url")]
    for url in [u for u in (info.get("thumbnail"), *choices[::-1][:2]) if u]:
        try:
            with ydl.urlopen(url) as r:
                image = Image.open(io.BytesIO(r.read(8_000_000))).convert("RGB")
            image.thumbnail((480, 480))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=82)
            return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
        except Exception:  # a missing picture is never a reason to fail
            continue
    return ""


def _live(info: dict) -> bool:
    return bool(info.get("is_live")) or info.get("live_status") in ("is_live", "is_upcoming")


def _entry(info: dict, n: int) -> dict:
    # A flat entry has a link of its own. The videos of one post share a link and are told apart by number.
    own = info.get("url") if info.get("_type") in ("url", "url_transparent") else None
    return {"title": info.get("title") or f"Video {n}", "seconds": info.get("duration") or 0,
            "url": own or "", "number": n}


def site(key: str) -> str:
    """The name people know, from yt-dlp's name for the part that handled it."""
    names = {"youtube": "YouTube", "twitter": "X", "tiktok": "TikTok", "generic": "", "soundcloud": "SoundCloud", "bilibili": "Bilibili"}
    return next((name for start, name in names.items() if key.lower().startswith(start)), key)


def look(ask: dict) -> dict:
    import yt_dlp
    with yt_dlp.YoutubeDL({**options(ask), "extract_flat": "in_playlist", "skip_download": True}) as ydl:
        info = ydl.extract_info(ask["url"], download=False)
        if not info:
            raise ValueError("no video")
        several = info.get("_type") in ("playlist", "multi_video")
        entries = [e for e in info.get("entries") or [] if e] if several else [info]
        if not entries:
            raise ValueError("no video")
        if not several and _live(info):
            return {"error": "This is live or hasn’t started. Try again once it’s over.", "stale": False}
        first = entries[0]
        if several and len(entries) == 1 and first.get("formats"):
            info = first
        return {
            "title": info.get("title") or first.get("title") or "Video",
            "site": site(info.get("extractor_key") or "") or (urlsplit(ask["url"]).hostname or "").removeprefix("www."),
            "by": info.get("uploader") or info.get("channel") or "" if info.get("extractor_key") != "Generic" else "",
            "heights": _heights(info),
            "silent": bool(info.get("formats")) and all(f.get("acodec") == "none" for f in info["formats"]),
            "soundOnly": bool(info.get("formats")) and all(f.get("vcodec") == "none" for f in info["formats"]),
            "picture": _picture(ydl, info) or _picture(ydl, first),
            "entries": [_entry(e, n) for n, e in enumerate(entries, 1)] if several
            else [{"title": info.get("title") or "Video", "seconds": info.get("duration") or 0, "url": ask["url"], "number": 0}],
        }


# --- downloading -------------------------------------------------------------

def choose(kind: str, fmt: str, quality: int) -> dict:
    """Ask for streams that fit the format, so that nothing has to be compressed again."""
    if kind == "sound":
        return {"format": "ba/b", **({"format_sort": ["acodec:aac"]} if fmt == "m4a" else {})}
    size = [f"res:{quality}" if quality else "res", "fps"]
    codecs = {"mp4": ["vcodec:h264", "acodec:aac"], "mov": ["vcodec:h264", "acodec:aac"],
              "webm": ["vcodec:vp9", "acodec:opus"]}.get(fmt, [])
    return {"format": "bv*+ba/b/bv*", "format_sort": size + codecs,
            "merge_output_format": {"mp4": "mp4/mkv", "mov": "mp4/mkv", "webm": "webm/mkv"}.get(fmt, "mkv")}


def get(ask: dict) -> dict:
    import time

    import yt_dlp
    parts: list[dict] = []
    last = 0.0

    class Loader(yt_dlp.YoutubeDL):
        def process_info(self, info):
            parts[:] = info.get("requested_formats") or [info]
            super().process_info(info)

    def progress(d):
        nonlocal last
        now = time.monotonic()
        if d["status"] != "downloading" or now - last < 0.3:
            return
        last = now
        # Picture and sound come one after the other; show them as one.
        sizes = [p.get("filesize") or p.get("filesize_approx") or 0 for p in parts]
        here = next((i for i, p in enumerate(parts) if p.get("format_id") == d["info_dict"].get("format_id")), 0)
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes") or 0
        part = done / total if total else 0
        if len(sizes) > 1 and all(sizes):
            share = (sum(sizes[:here]) + sizes[here] * part) / sum(sizes)
        else:
            share = (here + part) / max(1, len(parts))
        say(share=min(share, 1), speed=d.get("speed") or 0, left=d.get("eta") or 0 if len(parts) == here + 1 else 0)

    number = ask.get("number") or 0
    folder = Path(ask["folder"])
    opts = {**options(ask), **choose(ask["kind"], ask["format"], ask["quality"]),
            "outtmpl": str(folder / "media.%(ext)s").replace("\\", "/"), "progress_hooks": [progress],
            "updatetime": False, "match_filter": lambda i, incomplete=False: "live" if _live(i) else None,
            "postprocessors": [{"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True}]}
    if number:
        opts |= {"noplaylist": False, "playlist_items": str(number)}
    with Loader(opts) as ydl:
        ydl.extract_info(ask["url"], download=True)
    made = [p for p in folder.iterdir() if p.stem == "media" and p.suffix not in (".part", ".ytdl")]
    if not made:
        return {"error": "This is live or hasn’t started. Try again once it’s over.", "stale": False}
    return {"file": str(max(made, key=lambda p: p.stat().st_size))}


def main(text: str) -> None:
    ask = json.loads(text)
    if ask.get("engine"):
        sys.path.insert(0, ask["engine"])
    try:
        if ask["do"] == "version":
            import yt_dlp
            import yt_dlp.version
            say(version=yt_dlp.version.__version__)
        else:
            say(**{"look": look, "get": get}[ask["do"]](ask))
    except Exception as e:
        say(**explain(str(e) or type(e).__name__))
