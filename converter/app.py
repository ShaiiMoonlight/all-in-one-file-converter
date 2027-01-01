"""The page and the small server behind it, reachable only with this run's key."""
from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import subprocess
import webbrowser
from pathlib import Path

import anyio
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import thumbs
from .core import QUIET, WINDOWS, ConversionError, have
from .downloads import Downloads
from .engines import pdf as papers
from .engines import trim as cutting
from .jobs import Desk, Store
from .prefs import VERSION
from .update import Updates

log = logging.getLogger("converter")
STATIC = Path(__file__).parent / "static"
HELPERS = [
    {"id": "libreoffice", "tool": "soffice", "name": "LibreOffice", "url": "https://www.libreoffice.org/download/",
     "what": "Word, Excel and PowerPoint"},
    {"id": "calibre", "tool": "ebook-convert", "name": "Calibre", "url": "https://calibre-ebook.com/download",
     "what": "Kindle and other ebooks"},
]


class NeedsKey:
    """Other programs and websites can reach local ports, but don't have the key."""

    def __init__(self, app, key: str):
        self.app, self.key = app, key

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            given = dict(scope["headers"]).get(b"x-key", b"")
            if not hmac.compare_digest(given, self.key.encode()):
                return await JSONResponse({"error": "Not allowed."}, 403)(scope, receive, send)
        await self.app(scope, receive, send)


def show(path: Path, select: bool) -> None:
    if WINDOWS:
        if select:
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)], **QUIET)


def create_app(store: Store, downloads: Downloads, key: str, pick=None, on_open=None, updates: Updates | None = None,
               close=lambda: None, desk: Desk | None = None):
    """`pick(folder)` shows a file dialog; `on_open()` brings the window forward;
    `close()` ends the program so that an update can replace it."""
    settings, history = downloads.settings, downloads.history
    drawers = anyio.CapacityLimiter(3)   # drawing pictures mustn't hold up everything else
    desk = desk or Desk(convert=store)
    small, trim, pdf = (desk.stores.get(name) for name in ("compress", "trim", "pdf"))

    async def state(request: Request):
        q, out = request.query_params, {}
        with store.lock:
            if q.get("files") != str(store.files_version):
                out |= {"filesVersion": store.files_version, "files": [f.view() for f in store.files.values()]}
            if q.get("jobs") != str(store.jobs_version):
                out |= {"jobsVersion": store.jobs_version, "jobs": [j.view() for j in store.jobs.values()]}
        for name, page in (("small", small), ("trim", trim), ("pdf", pdf)):
            if page:
                with page.lock:
                    if q.get(name) != page.version:
                        out |= {f"{name}Version": page.version, name: page.view()}
        with downloads.lock:
            if q.get("links") != str(downloads.version):
                out |= {"linksVersion": downloads.version, "links": [k.view() for k in downloads.links.values()]}
        if updates and q.get("app") != str(updates.changes):
            out |= {"appVersion": updates.changes, "app": updates.view()}
        return JSONResponse(out)

    async def read(request: Request):
        """Things the page asks for only when it shows them."""
        what = request.path_params["what"]
        if what == "settings":
            return JSONResponse(settings.view())
        if what == "history":
            return JSONResponse(await anyio.to_thread.run_sync(history.view))
        if what == "about":
            return JSONResponse({"version": VERSION, "downloader": await anyio.to_thread.run_sync(downloads.sites.current)})
        q = request.query_params
        if what in ("strip", "frame") and trim:
            try:
                f = trim.find(q["id"])
                return JSONResponse({"pictures": await anyio.to_thread.run_sync(
                    lambda: trim.strip(f.id) if what == "strip" else [cutting.frame(f.path, float(q["at"]))])})
            except (KeyError, ValueError, ConversionError):
                return JSONResponse({"pictures": []})
        link = downloads.links.get(q.get("id", ""))
        if what == "picture" and link:
            return JSONResponse({"picture": link.picture})
        return JSONResponse({"error": "Not found."}, 404)

    async def play(request: Request):
        """The file itself, for the player on the page. Players can't send a header, so the key is in the address."""
        if not hmac.compare_digest(request.path_params["key"].encode(), key.encode()):
            return Response(status_code=403)
        try:
            f = trim.find(request.path_params["id"])
        except (KeyError, AttributeError):
            return Response(status_code=404)
        return FileResponse(f.path, media_type=mimetypes.guess_type(f.path.name)[0] or "application/octet-stream")

    async def thumb(request: Request):
        """A small picture of a file."""
        p = request.path_params
        if not hmac.compare_digest(p["key"].encode(), key.encode()):
            return Response(status_code=403)
        try:
            side = min(thumbs.SIDES, key=lambda s: abs(s - p["side"]))
            data = await anyio.to_thread.run_sync(desk.stores[p["page"]].thumb, p["id"], side, limiter=drawers)
        except (KeyError, AttributeError):
            return Response(status_code=404)
        except Exception:   # the file can still be converted
            log.info("could not draw a file", exc_info=True)
            return Response(status_code=404)
        return Response(data, media_type="image/png" if data[:4] == b"\x89PNG" else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    async def paper(request: Request):
        """A picture of one page of a PDF. Pictures can't send a header either."""
        p = request.path_params
        if not hmac.compare_digest(p["key"].encode(), key.encode()):
            return Response(status_code=403)
        try:
            f = pdf.find(p["id"])
            data = await anyio.to_thread.run_sync(papers.picture, f.path, p["n"], min(p["side"], 2400))
        except (KeyError, AttributeError):
            return Response(status_code=404)
        except Exception:   # one page that can't be drawn can still be moved
            log.warning("could not draw a page", exc_info=True)
            return Response(status_code=404)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    async def helpers(request: Request):
        return JSONResponse([{k: h[k] for k in ("id", "name", "what")} for h in HELPERS if not have(h["tool"])])

    async def act(request: Request):
        try:
            body = json.loads(await request.body() or "{}")
            return JSONResponse(await anyio.to_thread.run_sync(actions[request.path_params["name"]], body) or {})
        except ConversionError as e:
            return JSONResponse({"error": str(e)}, 400)
        except (KeyError, IndexError, StopIteration, TypeError, ValueError):
            return JSONResponse({"error": "That didn’t work. Try again."}, 400)

    def open_(body):
        store.add(body["paths"])
        if on_open:
            on_open()

    def pick_(body):
        if pick:
            desk.add(pick(bool(body.get("folder"))))

    def folder_(body):
        """Choose where results go."""
        name = body["setting"]
        if name not in ("convert_to", "download_to"):
            raise KeyError(name)
        if chosen := pick and pick(True):
            settings.change({name: str(chosen[0])})

    def update_(body):
        try:
            changed = downloads.sites.update()
        except Exception as e:
            log.warning("could not update the downloader", exc_info=True)
            raise ConversionError("Couldn’t check for a newer version. Check your internet connection.") from e
        return {"changed": changed, "downloader": downloads.sites.current()}

    def app_check(body):
        try:
            return {"found": updates.check()}
        except Exception as e:
            log.warning("could not look for a new version", exc_info=True)
            raise ConversionError("Couldn’t look for a new version. Check your internet connection.") from e

    def app_install(body):
        def idle():
            if desk.busy() or downloads.busy():
                raise ConversionError("Files are still being converted or downloaded. Update when they’re done.")
        idle()
        setup = updates.fetch()
        try:
            idle()   # something may have been started meanwhile
        except ConversionError:
            updates.wait()
            raise
        updates.install(setup, close)

    def show_(body):
        here = desk.stores[body.pop("page", "convert")]
        done = [j for j in here.jobs.values() if j.saved]
        if "history" in body:
            path = history.find(body["history"])
        elif "link" in body:
            items = downloads.links[body["link"]].items
            path = items[body["number"]].saved
        elif "job" in body:
            path = here.jobs[body["job"]].saved
        else:  # the folder most results went to
            folders = [j.saved.parent for j in done]
            path = max(set(folders), key=folders.count)
        if not path.exists():
            return {"error": "That file has been moved or deleted."}
        show(path, select=bool(body))

    actions = {
        "open": open_, "pick": pick_, "show": show_, "folder": folder_, "update": update_,
        "app-check": app_check, "app-install": app_install,
        "settings": lambda b: settings.change(b),
        "forget": lambda b: history.clear(),
        "look": lambda b: {"added": downloads.add(b["text"])},
        "download": lambda b: downloads.start(b["link"], b["items"], b["kind"], b["format"], b["quality"]),
        "stop": lambda b: downloads.stop(b["link"], b.get("items")),
        "drop-link": lambda b: downloads.remove(b["ids"]),
        "tidy": lambda b: downloads.tidy(),
        "convert-saved": lambda b: store.add([i.saved for i in downloads.links[b["link"]].items if i.saved]) and None,
        "page": lambda b: desk.turn(b["page"]),
        "limit": lambda b: small.set_limit(b["megabytes"]),
        "compress": lambda b: small.begin(),
        "cut-point": lambda b: {"at": cutting.cut_point(trim.find(b["file"]).path, float(b["start"]))},
        "trim": lambda b: trim.begin(b["file"], b["start"], b["end"], b["exact"]),
        "pdf-save": lambda b: pdf.begin(b["parts"], b["pictures"]),
        "convert": lambda b: store.start([(i["file"], i["target"]) for i in b["items"]]),
        "remove": lambda b: desk.stores[b.get("page", "convert")].remove(b.get("ids")),
        "get": lambda b: webbrowser.open(next(h["url"] for h in HELPERS if h["id"] == b["id"])) and None,
    }

    async def index(request: Request):
        # The window library runs its own scripts, such as the one for dropped files, through eval.
        page = (STATIC / "index.html").read_text("utf-8").replace("{theme}", settings["theme"]) \
            .replace("{glass}", "on" if settings["glass"] else "off")
        return HTMLResponse(page, headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-eval'; img-src 'self' data:; frame-ancestors 'none'",
            "Cache-Control": "no-store"})

    return NeedsKey(Starlette(routes=[
        Route("/", index),
        Route("/api/state", state),
        Route("/api/helpers", helpers),
        Route("/api/{what}", read),
        Route("/api/{name}", act, methods=["POST"]),
        Route("/play/{key}/{id}", play),
        Route("/thumb/{key}/{page}/{id}/{side:int}", thumb),
        Route("/paper/{key}/{id}/{n:int}/{side:int}", paper),
        Mount("/static", StaticFiles(directory=STATIC)),
    ]), key)
