import hashlib
import http.server
import json
import threading

import pytest
from starlette.testclient import TestClient

from converter import update
from converter.app import create_app
from converter.core import ConversionError
from converter.downloads import Downloads
from converter.jobs import Store
from converter.prefs import History, Settings
from converter.update import SETUP, Updates

BODY = b"MZ new version" * 1000


@pytest.fixture
def github(monkeypatch):
    """A stand-in for GitHub. Change `release` to change what it says."""
    release, ranges, cuts, asked = {}, [True], [], []   # cuts: how much to send before hanging up

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            if not self.path.endswith(".exe"):
                self.send_response(200 if release else 404)
                self.end_headers()
                return self.wfile.write(json.dumps(release).encode())
            start = int((self.headers["Range"] or "bytes=0-")[6:-1]) if ranges else 0
            asked.append(start)
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(BODY) - start))
            self.end_headers()
            self.wfile.write(BODY[start:start + cuts.pop(0)] if cuts else BODY[start:])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}/"
    monkeypatch.setattr(update, "PAUSE", 0)
    monkeypatch.setattr(update, "LATEST", base + "latest")
    monkeypatch.setattr(update, "FILES", base + "files/")

    def publish(version, **asset):
        release.update(tag_name=f"v{version}", assets=[{
            "name": SETUP, "size": len(BODY), "digest": "sha256:" + hashlib.sha256(BODY).hexdigest(),
            "browser_download_url": f"{base}files/{SETUP}", **asset}])
    publish.ranges, publish.cuts, publish.asked = ranges, cuts, asked
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield publish
    server.shutdown()


def test_nothing_new(tmp_path, github):
    u = Updates(tmp_path)
    assert u.due() and not u.check() and not u.due()
    for version in (update.VERSION, "0.9.9", "1.0.10"):
        github(version)
        assert not u.check() and u.state == ""


def test_newer_version_is_fetched(tmp_path, github):
    github("1.10.0")   # newer than 1.2.0, though it sorts before it as text
    u = Updates(tmp_path)
    assert u.check() and u.view() == {"state": "available", "version": "1.10.0", "share": 0}
    assert u.due()     # so it's offered again next time
    assert u.fetch().read_bytes() == BODY


@pytest.mark.parametrize("asset", [{"digest": "sha256:" + "0" * 64}, {"digest": None}, {"browser_download_url": "http://127.0.0.1:9/x.exe"}])
def test_only_the_published_file_is_accepted(tmp_path, github, asset):
    github("9.0", **asset)
    u = Updates(tmp_path)
    assert u.check()
    with pytest.raises(ConversionError, match="Nothing was changed"):
        u.fetch()
    assert u.state == "available" and not (tmp_path / "update").exists()


def test_carries_on_after_a_dropped_connection(tmp_path, github):
    github("9.0")
    u = Updates(tmp_path)
    u.check()
    github.cuts[:] = [5000, 0, 3000]
    assert u.fetch().read_bytes() == BODY and github.asked == [0, 5000, 5000, 8000]
    u.wait()
    github.ranges.clear()   # a server that can only start from the beginning
    github.cuts[:] = [5000]
    assert u.fetch().read_bytes() == BODY
    u.wait()
    github.cuts[:] = [0] * 9
    with pytest.raises(ConversionError, match="Nothing was changed"):
        u.fetch()
    assert u.state == "available"


def test_through_the_app(tmp_path, github, monkeypatch):
    settings = Settings(tmp_path)
    store, downloads, updates = Store(tmp_path / "work"), Downloads(tmp_path, settings, History(tmp_path, settings)), Updates(tmp_path)
    did = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **k: did.append(cmd[1:]))
    api = TestClient(create_app(store, downloads, "k", updates=updates, close=lambda: did.append("closed")), headers={"X-Key": "k"})
    assert api.post("/api/app-check", json={}).json() == {"found": False}
    assert api.post("/api/app-install", json={}).status_code == 400
    github("9.0")
    assert api.post("/api/app-check", json={}).json() == {"found": True}
    assert api.get("/api/state").json()["app"]["version"] == "9.0"
    busy = [True]
    monkeypatch.setattr(store, "busy", lambda: busy.pop(0) if busy else False)
    assert "still being" in api.post("/api/app-install", json={}).json()["error"] and not did
    busy[:] = [False, True]   # work started while it was downloading
    assert "still being" in api.post("/api/app-install", json={}).json()["error"] and not did
    assert updates.state == "available"
    assert api.post("/api/app-install", json={}).status_code == 200
    assert did == [["/S", "/UPDATE"], "closed"] and updates.state == "installing"
    downloads.close()
    store.close()
