"""The desktop window around the page."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from .app import create_app
from .compress import Compress
from .core import WINDOWS, ConversionError
from .downloads import Downloads
from .engines import compress, pdf, trim
from .jobs import Desk, Store
from .launch import HOME, OnlyOne
from .pdf import Pdf
from .prefs import History, Settings
from .trim import Trim
from .update import Updates

NAME = "File Converter"
WEBVIEW = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def ask(text: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(None, text, NAME, flags)


def _has_webview() -> bool:
    import winreg
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
                       (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients")):
        try:
            with winreg.OpenKey(root, f"{path}\\{WEBVIEW}") as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def serve(app) -> tuple[uvicorn.Server, int]:
    """Start the server in the background on whatever port is free."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, http="h11", ws="none", lifespan="off"))
    threading.Thread(target=server.run, args=([sock],), daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return server, sock.getsockname()[1]


def run(one: OnlyOne, paths: list[str]) -> None:
    log = HOME / "log.txt"
    logging.basicConfig(filename=log, level=logging.WARNING, filemode="w", encoding="utf-8",
                        format="%(asctime)s %(name)s %(message)s")
    settings = Settings(HOME)
    history = History(HOME, settings)
    store = Store(HOME / "work", settings=settings, history=history)
    desk = Desk(convert=store, compress=Compress(HOME / "work-compress", 2, settings, history),
                trim=Trim(HOME / "work-trim", 2, settings, history), pdf=Pdf(HOME / "work-pdf", 1, settings, history))
    downloads = Downloads(HOME, settings, history)
    updates = Updates(HOME)
    if settings["updates"] and updates.due():
        threading.Thread(target=updates.quietly, daemon=True).start()
    key = secrets.token_urlsafe(24)
    window, minimised = None, threading.Event()

    if not WINDOWS:  # for working on the program: use it from a browser
        server, port = serve(create_app(store, downloads, key, updates=updates, desk=desk))
        one.announce(port, key)
        store.add(paths)
        print(f"http://127.0.0.1:{port}/#{key}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            downloads.close()
            return desk.close()

    if not _has_webview():
        ask("File Converter needs Microsoft Edge WebView2. Search the web for “WebView2 Runtime”, "
            "install it from microsoft.com, then open File Converter again.", 0x10)
        sys.exit(1)

    import webview
    from webview.dom import DOMEventHandler

    def pick(folder: bool):
        kind = webview.FileDialog.FOLDER if folder else webview.FileDialog.OPEN
        return window.create_file_dialog(kind, allow_multiple=not folder) or []

    def forward():
        if window:
            if minimised.is_set():
                window.restore()
            window.on_top = True   # the only way Windows lets a program come forward
            window.on_top = False

    def dropped(event):
        found = [p for f in event["dataTransfer"]["files"] if (p := f.get("pywebviewFullPath"))]
        if found:
            desk.add(found)

    def loaded():
        window.dom.document.events.drop += DOMEventHandler(dropped, prevent_default=True)

    def closing():
        if desk.busy() or downloads.busy():
            # Yes/No, warning, "No" preselected, in front of everything
            return ask("Files are still being converted or downloaded. Close anyway?", 0x4 | 0x30 | 0x100 | 0x40000) == 6
        return True

    server, port = serve(create_app(store, downloads, key, pick, forward, updates, lambda: window.destroy(), desk))
    window = webview.create_window(NAME, f"http://127.0.0.1:{port}/#{key}", width=1180, height=820,
                                   min_size=(420, 480), background_color="#0a0a0b")
    window.events.loaded += loaded
    window.events.closing += closing
    window.events.minimized += minimised.set
    window.events.restored += minimised.clear
    window.events.maximized += minimised.clear
    one.announce(port, key)
    store.add(paths)
    webview.start(private_mode=True, storage_path=str(HOME / "webview"))
    downloads.close()
    desk.close()
    one.note.unlink(missing_ok=True)
    os._exit(0)  # the server thread has nothing left to save


def selftest(folder: Path) -> None:
    """Without a window: turn every sample into everything it can be, and report."""
    store = Store(HOME / "work")
    store.add([folder])
    while not all(f.ready for f in store.files.values()):
        time.sleep(0.1)
    tried, problems = [], []
    for n in range(max(len(f.targets) for f in store.files.values())):
        store.start([(f.id, list(f.targets)[n]) for f in store.files.values() if n < len(f.targets)])
        while store.busy():
            time.sleep(0.1)
        for j in list(store.jobs.values()):
            row = {"name": j.file.origin.name, **{k: getattr(j, k) for k in ("target", "status", "result", "message")}}
            if row not in tried:
                tried.append(row)
                if j.status != "done" or j.result == "changed":
                    problems.append(f"{row['name']} to {j.target}: {j.message}")
    for f in list(store.files.values()):   # and draw each one that has a picture
        if f.pictured():
            try:
                row = {"name": f.origin.name, "target": "picture", "status": "done", "to": len(store.thumb(f.id, 640))}
            except Exception as e:
                row = {"name": f.origin.name, "target": "picture", "status": "failed", "message": repr(e)}
                problems.append(f"{f.origin.name} picture: {e!r}")
            tried.append(row)
    room = HOME / "work" / "small"
    for f in list(store.files.values()):   # and make each one a third smaller
        try:
            facts = compress.look(f.path, f.format) if f.format else None
        except ConversionError:
            continue
        if not facts or facts.size < 20_000:
            continue
        room.mkdir()
        row = {"name": f.origin.name, "target": "smaller", "from": facts.size}
        try:
            out, kind, row["result"], row["message"] = compress.shrink(f.path, facts, facts.size * 2 / 3, room)
            row |= {"status": "done", "to": out.stat().st_size, "kind": kind}
        except Exception as e:
            row |= {"status": "failed", "message": repr(e)}
            problems.append(f"{row['name']} smaller: {e}")
        tried.append(row)
        shutil.rmtree(room)
    for f in list(store.files.values()):   # and keep the middle of each video and sound
        try:
            part = trim.look(f.path, f.format) if f.format else None
        except ConversionError:
            continue
        for exact in (True, False) if part and part.video else (True,) if part else ():
            room.mkdir()
            row = {"name": f.origin.name, "target": "trimmed" if exact else "trimmed sharply"}
            try:
                out, kind, row["result"], row["message"] = trim.cut(f.path, f.format, part, part.seconds * 0.4, part.seconds * 0.8, exact, room)
                row |= {"status": "done", "to": out.stat().st_size, "kind": kind, "pictures": len([p for p in trim.strip(f.path, part) if p])}
            except Exception as e:
                row |= {"status": "failed", "message": repr(e)}
            if row["status"] == "failed" or row["result"] == "changed":
                problems.append(f"{row['name']} {row['target']}: {row['message']}")
            tried.append(row)
            shutil.rmtree(room)
    papers = [f for f in store.files.values() if f.format == "pdf"]
    if papers:   # and turn, join, split and shrink the PDFs
        parts = [[(f.path, n, 1) for f in papers for n in range(pdf.look(f.path, "pdf").pages)], [(papers[0].path, 0, 0)]]
        for pictures in pdf.PICTURES:
            room.mkdir()
            row = {"name": f"{len(papers)} PDFs", "target": f"pdf {pictures}"}
            try:
                outs, row["result"] = pdf.save(parts, {str(f.path): f.origin.stem for f in papers}, pictures, room)
                row |= {"status": "done", "message": "", "to": [o.stat().st_size for o in outs], "picture": len(pdf.picture(outs[0], 0, 360))}
            except Exception as e:
                row |= {"status": "failed", "message": repr(e)}
            if row["status"] == "failed" or row["result"] == "changed":
                problems.append(f"{row['target']}: {row['message']}")
            tried.append(row)
            shutil.rmtree(room)
    report = {"refused": {f.origin.name: f.error for f in store.files.values() if f.error},
              "tried": tried, "problems": problems}
    (folder / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), "utf-8")
    store.close()
