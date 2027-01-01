# File Converter

A Windows app that converts files without losing anything, and downloads videos and
sound from links. Drop in any mix of files and press Convert, or paste a link and
press Download. Converting happens entirely on your computer.

## Install it

1. [Download File.Converter.Setup.exe](../../releases/latest/download/File.Converter.Setup.exe).
2. Run it. If Windows says it doesn't recognise the program, choose **More info**,
   then **Run anyway**.

It needs Windows 10 or 11 and doesn't ask for an administrator password.

When there's a new version, an **Update** button appears in the app. One click installs it.

## Use it

- Drop files or folders on the window or the desktop icon, or use the buttons.
- Or right-click files in Explorer and choose **Convert with File Converter**. On
  Windows 11 it's under **Show more options**.
- Originals are never changed, and nothing is ever overwritten.

Excel, PowerPoint and older Word files, and turning documents into PDF, need the free
[LibreOffice](https://www.libreoffice.org/download/). Ebooks for Kindle need the free
[Calibre](https://calibre-ebook.com/download). Install either and those choices appear.

## Make files smaller

Open **Compress**, pick a size such as 10 MB, and drop in videos, sound or pictures.
Each one is brought under that size, and you see what to expect before you start. Some
fit without losing anything; the rest lose some detail and say so. Files that already
fit are left alone.

## Trim

Open **Trim**, drop in a video or recording, and drag the two handles to the part you
want. Sound is cut anywhere without losing anything. A video kept as an exact copy can
only start at certain points, so it may begin a moment early; choose **To the split
second** to start exactly where you said, compressed again at high quality.

## PDFs

Open **PDF** and drop in one or more. Every page is shown: drag pages into the order you
want, turn them, take some out, or split the PDF where you like. Several PDFs become one.
Pages are moved without being redrawn, and each is checked against your original. To make
a PDF smaller, choose how sharp its pictures and scans stay; typed text is never touched.

## Download from a link

Paste a link to a video, post or playlist and pick video or sound only. It's saved
exactly as the site sends it and repacked into the format you choose. MP3 and a few
other choices lose something, and say so.

- Sites that need you to sign in: turn on **Use my Firefox sign-ins** in Settings.
- Copy-protected services such as Netflix don't work.
- Sites change often. The part that understands them, [yt-dlp](https://github.com/yt-dlp/yt-dlp),
  updates itself when you use it.
- Only download what you made or are allowed to save.

## What the signs mean

- **=** An exact match. After converting, the result is compared with your
  original. If the check fails, it says so.
- **≈** Not exact. These formats are hidden under "More formats", are never
  chosen for you, and say what changes.

"Exact" means every pixel, sound sample, value or packed file is the same.
Details around the content, such as some tags, can still differ; anything
notable, such as a dropped cover picture, is written next to the format.

## What it converts

| Kind | Reads | Exact targets, when the file allows it |
| --- | --- | --- |
| Images | PNG, JPG, WebP, TIFF, HEIC, AVIF, JPEG XL, JPEG 2000, GIF, BMP, TGA, PPM, ICO, SVG, PSD, EXR, HDR | PNG, WebP, TIFF, JPEG XL, JPEG 2000, BMP, TGA, PPM, GIF, PDF |
| Audio | MP3, WAV, FLAC, M4A, AIFF, OGG, Opus, AAC, WMA, WavPack, AC3, AMR, MKA | FLAC, WAV, M4A (ALAC), AIFF, WavPack, MKA |
| Video | MP4, MKV, MOV, WebM, AVI, TS, MPG, WMV, FLV, OGV, 3GP | MP4, MKV, MOV, WebM, by copying the streams |
| Data | JSON, JSON Lines, YAML, TOML, CSV, TSV, XML | JSON, JSON Lines, YAML, TOML, CSV, TSV, Excel |
| Archives | ZIP, 7Z, RAR, TAR (and .gz .bz2 .xz .zst), ISO, CAB, GZ, BZ2, XZ | ZIP, 7Z, TAR and its variants |
| Comics | CBZ, CBR, CB7, CBT | CBZ, CB7, CBT |
| Fonts | TTF, OTF, WOFF, WOFF2 | TTF or OTF, WOFF, WOFF2 |
| Subtitles | SRT, WebVTT, ASS | SRT, WebVTT |
| 3D models | STL, OBJ, PLY, GLB, OFF, 3MF | From STL to all the others |
| Documents | Word, OpenDocument, RTF, PDF, Markdown, HTML, RST, LaTeX, text | Text to HTML only |
| Spreadsheets, slides, ebooks | Excel, PowerPoint, OpenDocument, EPUB, MOBI, AZW3, FB2 | None |

## Work on it

`packaging/build.sh` makes the Windows installer, on Linux, in `dist/`. The top
of that file lists what it needs. The converter itself also runs from source, on any
system, with FFmpeg, Pandoc, ImageMagick and libarchive's `bsdtar` on the PATH:

```bash
pip install -r requirements-dev.txt
```

```bash
python -m converter
```

```bash
pytest -n 4
```

To add a format: name it in `converter/formats.py`, recognise it in
`converter/detect.py`, and list it in the matching file in `converter/engines/`.
A target may only be marked lossless if that engine's `verify` can prove it.

To release a new version, change `VERSION` in `converter/prefs.py` on `main`. GitHub
tests it, builds the installer and publishes it.

## Licence

[AGPL-3.0](LICENSE). The app comes with other free programs, each under its own
licence: FFmpeg, ImageMagick, Pandoc, libarchive, Deno and yt-dlp. Their licences are
installed with it, in `_internal/tools/licences`.
