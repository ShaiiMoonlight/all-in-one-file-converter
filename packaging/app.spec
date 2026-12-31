# PyInstaller recipe: one folder, no console window.
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

import sys

# yt-dlp stays out of the program itself so it can be updated (see converter/sites.py).
# What it may need, now or in a later version, has to come along: its packages and all of Python.
SITES = ("yt_dlp", "yt_dlp_ejs")
datas = [("../converter/static", "converter/static")] + collect_data_files("docx") + collect_data_files("trimesh")
binaries, hidden = [], collect_submodules("converter") + collect_submodules("uvicorn")
for package in ("pillow_jxl", "pillow_heif", "resvg_py", "pymupdf"):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hidden += h
hidden += collect_submodules("yt_dlp") + ["Cryptodome", "mutagen", "websockets", "brotli", "certifi", "requests", "urllib3"]
hidden += [m for m in sys.stdlib_module_names
           if m not in ("antigravity", "this", "idlelib", "turtledemo", "turtle", "tkinter", "test", "ensurepip", "lib2to3")]

a = Analysis(["../converter/__main__.py"], pathex=[".."], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "scipy", "pytest", "IPython", "onnxruntime", "pymupdf_layout", "pymupdf4llm"])
# OpenCV is only used on still pictures, so its video library can stay behind.
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
a.pure = [p for p in a.pure if p[0].split(".")[0] not in SITES]
a.datas = [d for d in a.datas if not d[0].replace("\\", "/").startswith(tuple(f"{s}/" for s in SITES))]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="File Converter", console=False, icon="../build/icon.ico")
COLLECT(exe, a.binaries, a.datas, name="File Converter")
