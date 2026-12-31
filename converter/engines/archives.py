"""Archives and comic books, repacked by libarchive without unpacking to disk."""
from __future__ import annotations

import bz2
import gzip
import hashlib
import lzma
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from ..core import ConversionError, QUIET, Target, have, run, tool

WRITE = {
    "zip": ["--format", "zip"], "7z": ["--format", "7zip"], "tar": ["--format", "pax"],
    "tgz": ["--format", "pax", "-z"], "tbz": ["--format", "pax", "-j"],
    "txz": ["--format", "pax", "-J"], "tzst": ["--format", "pax", "--zstd"],
    "cbz": ["--format", "zip"], "cb7": ["--format", "7zip"], "cbt": ["--format", "pax"],
}
ARCHIVES = ("zip", "7z", "tar", "tgz", "tbz", "txz", "tzst")
COMICS = ("cbz", "cb7", "cbt")
READ_ONLY = ("rar", "iso", "cab", "cbr")
STREAMS = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}
UTF8 = {"LC_ALL": "C.UTF-8"}


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt in STREAMS:
        return [Target(t, True, "Every byte kept") for t in STREAMS if t != fmt]
    if not have("bsdtar") or fmt not in (*WRITE, *READ_ONLY):
        return []
    group = COMICS if fmt.startswith("cb") else ARCHIVES
    what = "Every page kept" if group is COMICS else "Every file kept"
    return [Target(t, True, what) for t in group if t != fmt]


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{target}"
    try:
        if fmt in STREAMS:
            with STREAMS[fmt](src, "rb") as i, STREAMS[target](out, "wb") as o:
                shutil.copyfileobj(i, o, 1 << 20)
        else:
            # Relative names, because libarchive stumbles over accents in Windows paths.
            run(["bsdtar", "-cf", os.path.relpath(out, src.parent), *WRITE[target], f"@{src.name}"],
                env=UTF8, cwd=src.parent)
    except (OSError, EOFError, lzma.LZMAError) as e:
        raise ConversionError(f"This archive is damaged: {e}") from e
    except ConversionError as e:
        if "passphrase" in str(e).lower() or "encrypt" in str(e).lower():
            raise ConversionError("This archive has a password. Unlock it first.") from e
        raise
    return [out]


def _digest(stream) -> str:
    h = hashlib.sha256()
    while chunk := stream.read(1 << 20):
        h.update(chunk)
    return h.hexdigest()


def manifest(path: Path) -> list[tuple]:
    """Sorted (name, kind, digest or link) for everything in the archive."""
    proc = subprocess.Popen([tool("bsdtar"), "-cf", "-", "--format", "pax", f"@{path.name}"], cwd=path.parent,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={**os.environ, **UTF8}, **QUIET)
    entries, digests = [], {}
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for m in tar:
                name = m.name.strip("/").removeprefix("./")
                if m.isfile():
                    digests[name] = _digest(tar.extractfile(m))
                    entries.append((name, "file", digests[name]))
                elif m.islnk():
                    entries.append((name, "file", digests.get(m.linkname.removeprefix("./"), "?")))
                elif m.issym():
                    entries.append((name, "link", m.linkname))
                elif name not in ("", "."):
                    entries.append((name, "folder", ""))
    finally:
        proc.stdout.close()
        code = proc.wait()
    if code:
        raise ConversionError("The archive couldn't be read back.")
    return sorted(entries)


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    if fmt in STREAMS:
        with STREAMS[fmt](src, "rb") as a, STREAMS[target](outs[0], "rb") as b:
            return _digest(a) == _digest(b)
    return manifest(src) == manifest(outs[0])
