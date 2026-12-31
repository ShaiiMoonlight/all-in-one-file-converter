"""Downloads, against a small website of our own."""
import hashlib
import http.server
import io
import json
import re
import subprocess
import threading
import time
import zipfile

import pytest
from PIL import Image
from starlette.testclient import TestClient

from converter import sites
from converter.app import create_app
from converter.core import ConversionError
from converter.downloads import Downloads, links_in, safe_name
from converter.engines.av import probe
from converter.fetch import choose, explain, site
from converter.jobs import Store
from converter.prefs import History, Settings


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    root = tmp_path_factory.mktemp("web")
    ff = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2"]
    h264 = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    subprocess.run([*ff, *h264, root / "a.mp4"], check=True)
    subprocess.run([*ff[:-4], *h264[:4], root / "quiet.mp4"], check=True)
    (root / "hls").mkdir()
    subprocess.run([*ff, *h264, "-hls_time", "1", "-hls_playlist_type", "vod", root / "hls/v.m3u8"], check=True)
    (root / "two.html").write_text("<html><head><title>Two clips</title></head><body>"
                                   "<video src='a.mp4'></video><video src='quiet.mp4'></video></body></html>")
    (root / "none.html").write_text("<html><head><title>x</title></head><body>Nothing</body></html>")
    Image.new("RGB", (64, 36), "red").save(root / "p.png")
    (root / "og.html").write_text('<html><head><title>A clip: “é/ü?”</title><meta property="og:video" content="{0}/a.mp4">'
                                  '<meta property="og:image" content="{0}/p.png"></head></html>')

    class Site(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=str(root))

        def log_message(self, *a): pass

        def do_GET(self):
            if self.path == "/slow.mp4":
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", "50000000")
                self.end_headers()
                try:
                    for _ in range(600):
                        self.wfile.write(bytes(20000))
                        time.sleep(0.05)
                except OSError:
                    pass
            elif self.path == "/login":
                self.send_error(403, "log in to continue")
            else:
                super().do_GET()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    base = f"http://127.0.0.1:{server.server_port}"
    page = root / "og.html"
    page.write_text(page.read_text("utf-8").replace("{0}", base), "utf-8")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield base
    server.shutdown()


@pytest.fixture
def d(tmp_path, monkeypatch):
    monkeypatch.setattr(sites, "INDEX", "http://127.0.0.1:9")   # no real updates
    settings = Settings(tmp_path)
    settings.change({"download_to": str(tmp_path / "Saved é")})
    d = Downloads(tmp_path, settings, History(tmp_path, settings))
    (d.sites.home / "checked").touch()
    yield d
    d.close()


def until(test, limit=60):
    end = time.time() + limit
    while time.time() < end:
        if test():
            return
        time.sleep(0.03)
    raise AssertionError("too slow")


def look(d, url):
    d.add(url)
    link = next(iter(d.links.values()))
    until(lambda: link.status != "looking")
    return link


def save(d, link, kind, fmt, quality=0, numbers=(0,)):
    d.start(link.id, list(numbers), kind, fmt, quality)
    until(lambda: not d.busy())
    return link.items[numbers[0]]


def test_links_in():
    assert links_in("see https://x.com/a/1, and youtu.be/abc?t=1\nhttps://x.com/a/1") == ["https://x.com/a/1", "https://youtu.be/abc?t=1"]
    assert links_in("ytsearch:cats file:///etc/passwd C:\\a hello, a.b javascript:alert(1)") == ["https://a.b"]


def test_names_windows_accepts():
    assert safe_name('a/b: "c"? <d>|*. ') == "a⁄b꞉ 'c'？ ‹d›-＊"
    assert safe_name("CON") == "_CON" and safe_name("nul.txt") == "_nul.txt" and safe_name(" .. ") == "Video"
    assert len(safe_name("x" * 500)) == 120


def test_problems_are_explained():
    assert (site("YoutubeTab"), site("Youtube"), site("Generic"), site("Vimeo")) == ("YouTube", "YouTube", "", "Vimeo")
    assert "person" in explain("ERROR: [youtube] x: Sign in to confirm you’re not a bot")["error"]
    assert "country" in explain("The uploader has not made this video available in your country")["error"]
    assert "copy-protected" in explain("The requested site is known to use DRM protection.")["error"]
    assert explain("KeyError('zz')")["stale"] and not explain("HTTP Error 429: Too Many Requests")["stale"]


def test_formats_are_real_to_the_downloader(d):
    import yt_dlp
    for kind, fmts in (("video", ("mp4", "mkv", "webm", "mov")), ("sound", ("original", "mp3", "m4a"))):
        for fmt in fmts:
            for q in (0, 1080):
                yt_dlp.YoutubeDL({"quiet": True, **choose(kind, fmt, q)}).close()


@pytest.mark.parametrize("quality,fmt,expected", [
    (0, "mp4", ["v9-2160", "a1"]), (1080, "mp4", ["h264-1080", "a1"]), (1080, "webm", ["v9-1080", "a2"]), (0, "mkv", ["v9-2160", "a2"])])
def test_streams_that_fit_are_chosen(quality, fmt, expected):
    import yt_dlp
    v = [{"format_id": f"{n}-{h}", "vcodec": c, "acodec": "none", "height": h, "width": h * 16 // 9, "ext": e, "url": "http://x/", "fps": 30}
         for n, c, e, hs in (("h264", "avc1.64", "mp4", (720, 1080)), ("v9", "vp9", "webm", (720, 1080, 2160))) for h in hs]
    a = [{"format_id": n, "vcodec": "none", "acodec": c, "ext": e, "abr": 128, "url": "http://x/"}
         for n, c, e in (("a1", "mp4a.40.2", "m4a"), ("a2", "opus", "webm"))]
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, **choose("video", fmt, quality)}) as y:
        info = y.process_ie_result({"id": "1", "title": "t", "formats": v + a, "extractor": "x", "webpage_url": "http://x"}, download=False)
    assert [f["format_id"] for f in info["requested_formats"]] == expected


def test_video_and_sound(d, web, tmp_path):
    link = look(d, f"{web}/og.html")
    assert link.status == "ready", link.error
    assert "clip" in link.info["title"] and link.picture.startswith("data:image/jpeg")
    a = save(d, link, "video", "mp4")
    assert (a.status, a.result) == ("done", "lossless"), a.message
    assert a.saved.parent == tmp_path / "Saved é" and a.saved.suffix == ".mp4" and probe(a.saved).video
    first = a.saved
    assert save(d, link, "video", "mp4").saved.stem == first.stem + " (2)"
    k = save(d, link, "video", "mkv")
    assert k.result == "lossless" and k.saved.suffix == ".mkv"
    s = save(d, link, "sound", "original")
    assert s.result == "lossless" and s.saved.suffix == ".m4a" and not probe(s.saved).video
    m = save(d, link, "sound", "mp3")
    assert m.result == "lossy" and "discards" in m.message and probe(m.saved).audio[0]["codec_name"] == "mp3"
    assert [h["what"] for h in d.history.view()] == ["downloaded"] * 5
    assert not list(d.root.iterdir())


def test_streamed_video(d, web):
    item = save(d, look(d, f"{web}/hls/v.m3u8"), "video", "mp4")
    assert item.status == "done" and item.result == "lossless", item.message


def test_several_on_one_page(d, web):
    link = look(d, f"{web}/two.html")
    assert len(link.items) == 2, link.error
    save(d, link, "video", "mp4", numbers=(0, 1))
    assert [i.status for i in link.items] == ["done", "done"], [i.message for i in link.items]
    assert sorted(bool(probe(i.saved).audio) for i in link.items) == [False, True]
    d.tidy()
    assert not d.links


def test_no_sound(d, web):
    item = save(d, look(d, f"{web}/quiet.mp4"), "sound", "original")
    assert item.status == "failed" and "no sound" in item.message


@pytest.mark.parametrize("page,words", [("none.html", "No video"), ("gone.mp4", "any more"), ("login", "signed in")])
def test_failures_say_why(d, web, page, words):
    link = look(d, f"{web}/{page}")
    assert link.status == "failed" and words in link.error


def test_stopping_is_quick(d, web):
    d.add(f"{web}/slow.mp4")
    link = next(iter(d.links.values()))
    until(lambda: link.status != "looking")
    d.start(link.id, [0], "video", "mp4", 0)
    until(lambda: link.items[0].share > 0)
    began = time.time()
    d.stop(link.id)
    until(lambda: not d.busy())
    assert link.items[0].status == "stopped" and time.time() - began < 3 and not list(d.root.iterdir())


def test_nonsense_is_refused(d):
    with pytest.raises(ConversionError, match="link"):
        d.add("hello there")


def test_api(d, web, tmp_path):
    store = Store(tmp_path / "work", settings=d.settings, history=d.history)
    api = TestClient(create_app(store, d, "k"), headers={"X-Key": "k"})
    assert api.post("/api/look", json={"text": "nope"}).status_code == 400
    assert api.post("/api/look", json={"text": f"{web}/a.mp4"}).json() == {"added": 1}
    link = next(iter(d.links.values()))
    until(lambda: link.status == "ready")
    seen = api.get("/api/state").json()
    assert seen["links"][0]["items"][0]["title"] and "/api/" not in json.dumps(seen)
    for bad in ({"items": [5]}, {"format": "exe"}, {"kind": "x"}, {"quality": "best"}, {"link": "zz"}):
        good = {"link": link.id, "items": [0], "kind": "video", "format": "mp4", "quality": 0}
        assert api.post("/api/download", json={**good, **bad}).status_code == 400
    api.post("/api/download", json=good)
    until(lambda: link.items[0].status == "done")
    api.post("/api/convert-saved", json={"link": link.id})
    until(lambda: store.files and all(f.ready for f in store.files.values()))
    assert api.get("/api/history").json()[0]["source"]
    assert api.post("/api/settings", json={"theme": "pink"}).status_code == 400
    assert api.post("/api/settings", json={"theme": "dark", "prefer": {"image": "png"}}).status_code == 200
    assert Settings(tmp_path)["theme"] == "dark" and api.get("/api/settings").json()["prefer"] == {"image": "png"}
    api.post("/api/forget", json={})
    assert api.get("/api/history").json() == []
    assert api.get("/api/nothing").status_code == 404
    store.close()


def test_damaged_settings_fall_back(tmp_path):
    (tmp_path / "settings.json").write_text('{"theme": [], "quality": 1080, "download_to": "relative"}')
    s = Settings(tmp_path)
    assert (s["theme"], s["quality"], s["download_to"]) == ("system", 1080, "")
    (tmp_path / "settings.json").write_text("{")
    assert Settings(tmp_path)["quality"] == 0


def test_converted_files_can_go_to_one_folder(tmp_path):
    settings = Settings(tmp_path)
    settings.change({"convert_to": str(tmp_path / "All/of it")})
    store = Store(tmp_path / "work", settings=settings, history=History(tmp_path, settings))
    Image.new("RGB", (5, 5)).save(tmp_path / "a.png")
    store.add([tmp_path / "a.png"])
    until(lambda: all(f.ready for f in store.files.values()))
    store.start([(f.id, "bmp") for f in store.files.values()])
    until(lambda: not store.busy())
    assert (tmp_path / "All/of it/a.bmp").exists() and store.history.view()[0]["what"] == "converted"
    store.close()


@pytest.fixture
def index(tmp_path_factory):
    """A stand-in for PyPI, offering a far newer version."""
    root = tmp_path_factory.mktemp("index")
    served = {}

    def wheel(name, version, files, broken=False):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        data = out.getvalue()
        served[f"/{name}.whl"] = data
        return {"filename": f"{name}-py3-none-any.whl", "url": f"{base}/{name}.whl",
                "digests": {"sha256": "0" * 64 if broken else hashlib.sha256(data).hexdigest()}}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            self.send_response(200 if self.path in served else 404)
            self.end_headers()
            self.wfile.write(served.get(self.path, b""))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}"

    def offer(version="2999.1.1", real="2999.1.1", broken=False):
        need = ['yt-dlp-ejs==9.9; extra == "default"', 'yt-dlp-ejs==8; extra == "other"']
        files = {"yt_dlp/__init__.py": "", "yt_dlp/version.py": f"__version__ = '{real}'"}
        served["/yt-dlp/json"] = json.dumps({"info": {"version": version, "requires_dist": need},
                                             "urls": [wheel("yt_dlp", version, files, broken)]}).encode()
        served["/yt-dlp-ejs/9.9/json"] = json.dumps({"info": {}, "urls": [wheel("ejs", "9.9", {"yt_dlp_ejs/__init__.py": ""})]}).encode()
        return base
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield offer
    server.shutdown()


def test_downloader_updates_itself(tmp_path, index, monkeypatch):
    monkeypatch.setattr(sites, "INDEX", index())
    s = sites.Sites(tmp_path)
    assert s.due() and re.match(r"20\d\d\.", s.current())
    assert s.update() and s.current() == "2999.1.1" and not s.due()
    assert (tmp_path / "engine/2999.1.1/yt_dlp_ejs").is_dir()
    assert sites.Sites(tmp_path).current() == "2999.1.1" and not s.update()


@pytest.mark.parametrize("how", [{"broken": True}, {"real": "1.0"}])
def test_bad_update_is_not_used(tmp_path, index, monkeypatch, how):
    monkeypatch.setattr(sites, "INDEX", index(**how))
    s = sites.Sites(tmp_path)
    before = s.current()
    with pytest.raises(ValueError):
        s.update()
    assert s.current() == before and s.folder() == "" and not (tmp_path / "engine/fresh").exists()
