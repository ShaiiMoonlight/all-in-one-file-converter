#!/bin/bash
# Builds "File Converter Setup.exe" on Linux, using Wine to run the Windows tools.
#
# Needs: wine64, nsis, 7z, uv, micromamba, and Python with Pillow and pefile.
# usage: packaging/build.sh [WORK_FOLDER]
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(realpath -m "${1:-$root/build}")
python=3.13.17
version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$root/converter/prefs.py")
export WINEPREFIX=$work/wine WINEDEBUG=-all WINEDLLOVERRIDES="mshtml=;ucrtbase=n,b" PYTHONUTF8=1
wine=$(command -v wine64 || echo /usr/lib/wine/wine64)
mkdir -p "$work" "$root/dist"
cd "$work"

# Windows' own Python, and the packages as they are on Windows
if [ ! -e python/python.exe ]; then
  curl -sSfo python.zip "https://api.nuget.org/v3-flatcontainer/python/$python/python.$python.nupkg"
  7z x -y -onuget python.zip > /dev/null && mv nuget/tools python
fi
{ sed 's/;.*//' "$root/requirements.txt"; echo pyinstaller; } > packages.txt
uv pip install -q --python-platform x86_64-pc-windows-msvc --python-version "${python%.*}" \
  --target python/Lib/site-packages --link-mode copy -r packages.txt

# The converters
[ -e converters ] || micromamba create -y -q -p "$work/converters" --platform win-64 --override-channels \
  -c conda-forge "ffmpeg=*=gpl*" "imagemagick=*=imagemagick*" libarchive pandoc
python3 "$root/packaging/collect_tools.py" converters tools

# Wine's C runtime is missing functions NumPy uses, so borrow the real one
[ -e wine ] || "$wine" wineboot -i 2>&1 | cat
cp converters/ucrtbase.dll wine/drive_c/windows/system32/

rm -rf app && mkdir -p app/build && cp -r "$root/converter" "$root/packaging" app/
python3 "$root/packaging/make_icon.py" app/build/icon.ico
# (piped through cat because Wine can't write to some kinds of output)
(cd app && "$wine" ../python/python.exe -m PyInstaller packaging/app.spec --noconfirm --log-level WARN < /dev/null 2>&1 | cat)
inside="app/dist/File Converter/_internal"
cp -r tools "$inside/tools"
packages=python/Lib/site-packages
cp "$packages/bin/deno.exe" "$inside/tools/"   # runs the scripts YouTube asks for
mkdir -p "$inside/engine" "$inside/tools/licences/downloader"
cp -r "$packages"/yt_dlp "$packages"/yt_dlp_ejs "$inside/engine/"
find "$inside/engine" -name __pycache__ -prune -exec rm -r {} +
sed -n "s/^__version__ = '\(.*\)'/\1/p" "$packages/yt_dlp/version.py" > "$inside/engine/version.txt"
for p in yt_dlp yt_dlp_ejs deno; do
  find "$packages/$p"-*.dist-info -iname 'licen*' -type f | while read -r f; do cp "$f" "$inside/tools/licences/downloader/$p-$(basename "$f")"; done
done
# PyInstaller leaves these out under Wine, and not every PC has them
cp converters/msvcp140*.dll "$inside/"

makensis -V2 -DVERSION="$version" -DSOURCE="$work/app/dist/File Converter" -DICON="$work/app/build/icon.ico" \
  -DOUT="$root/dist/File Converter Setup.exe" "$root/packaging/installer.nsi"
ls -lh "$root/dist"
