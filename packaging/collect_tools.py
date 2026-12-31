"""Copy the converters out of a Windows conda environment, with only the DLLs they load.

usage: collect_tools.py ENVIRONMENT OUTPUT
"""
import json
import shutil
import sys
from pathlib import Path

import pefile

PROGRAMS = ("ffmpeg", "ffprobe", "pandoc", "magick", "bsdtar")
env, out = Path(sys.argv[1]), Path(sys.argv[2])
places = (env / "Library/bin", env)
shutil.rmtree(out, ignore_errors=True)
out.mkdir(parents=True)


def find(name: str) -> Path | None:
    for place in places:
        for p in place.glob("*"):
            if p.name.lower() == name.lower():
                return p


def imports(path: Path) -> list[str]:
    pe = pefile.PE(path, fast_load=True)
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY[f"IMAGE_DIRECTORY_ENTRY_{n}"] for n in ("IMPORT", "DELAY_IMPORT")])
    found = getattr(pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])
    return [e.dll.decode() for e in found]


waiting, taken = [f"{p}.exe" for p in PROGRAMS], {}
while waiting:
    name = waiting.pop()
    if name.lower() in taken:
        continue
    if name.lower().startswith(("api-ms-", "ucrtbase")) or (path := find(name)) is None:  # part of Windows
        continue
    taken[name.lower()] = path
    waiting += imports(path)
for path in taken.values():
    shutil.copy2(path, out)
for path in env.glob("Library/etc/ImageMagick-7/*.xml"):
    shutil.copy2(path, out)

# These are free programs, whose licences ask to travel with them.
licences = out / "licences"
for info in env.glob("conda-meta/*.json"):
    package = json.loads(info.read_text("utf-8"))
    if any((env / f) in taken.values() for f in package["files"]):
        source = Path(package.get("extracted_package_dir", "")) / "info/licenses"
        if source.is_dir():
            shutil.copytree(source, licences / package["name"], dirs_exist_ok=True)
print(f"{len(taken)} files, {sum(p.stat().st_size for p in out.rglob('*') if p.is_file()) / 1e6:.0f} MB")
