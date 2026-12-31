import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image
from starlette.testclient import TestClient

from converter.app import create_app
from converter.downloads import Downloads
from converter.jobs import Store
from converter.launch import OnlyOne
from converter.prefs import History, Settings

KEY = {"X-Key": "k"}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "work")
    yield s
    s.close()


@pytest.fixture
def downloads(tmp_path):
    settings = Settings(tmp_path)
    d = Downloads(tmp_path, settings, History(tmp_path, settings))
    yield d
    d.close()


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "Mes Documents é"
    d.mkdir()
    return d


def png(path, colour="red"):
    path.parent.mkdir(exist_ok=True)
    Image.new("RGB", (9, 9), colour).save(path, "PNG")
    return path


def settle(store, limit=40):
    end = time.time() + limit
    while time.time() < end:
        if all(f.ready for f in store.files.values()) and not store.busy():
            return {f.origin.name: f for f in store.files.values()}
        time.sleep(0.02)
    raise AssertionError("too slow")


def convert(store, target, *paths):
    store.add(paths)
    settle(store)
    store.start([(f.id, target) for f in store.files.values() if f.targets])
    settle(store)
    return list(store.jobs.values())


def test_saves_beside_the_original_without_overwriting(store, docs):
    src = png(docs / "Été 1.png")
    before = src.read_bytes(), src.stat().st_mtime_ns
    (docs / "Converted").mkdir()
    (docs / "Converted/Été 1.webp").write_text("mine")
    job, = convert(store, "webp", src)
    assert job.result == "lossless" and job.saved == docs / "Converted/Été 1 (2).webp"
    assert Image.open(job.saved).format == "WEBP"
    assert (docs / "Converted/Été 1.webp").read_text() == "mine"
    assert (src.read_bytes(), src.stat().st_mtime_ns) == before
    store.remove()
    assert src.exists() and job.saved.exists() and not list(store.root.iterdir())


def test_folder_skips_old_results_and_junk(store, docs):
    png(docs / "a.png"), png(docs / "sub/a.png"), png(docs / "Converted/old.png")
    (docs / "Thumbs.db").write_bytes(b"x")
    assert store.add([docs]) == 2
    assert store.add([docs / "a.png"]) == 0
    jobs = convert(store, "bmp")
    assert {j.saved.parent.parent for j in jobs} == {docs, docs / "sub"}


def test_bad_files_do_not_stop_the_rest(store, docs):
    png(docs / "bad.png").write_bytes((docs / "bad.png").read_bytes()[:45])
    (docs / "odd.qqq").write_bytes(b"\0\1\2\3")
    (docs / "empty.txt").touch()
    store.add([png(docs / "ok.png"), docs / "gone.png", docs])
    fs = settle(store)
    assert "supported" in fs["odd.qqq"].error and "empty" in fs["empty.txt"].error
    assert "moved" in fs["gone.png"].error and fs["bad.png"].error
    assert [j.status for j in convert(store, "tiff")] == ["done"]


def test_several_pages_get_a_folder(store, docs):
    Image.new("L", (5, 5)).save(docs / "scan.tif", save_all=True, append_images=[Image.new("L", (5, 5), 9)])
    job, = convert(store, "png", docs / "scan.tif")
    assert job.saved.name == "scan (png)" and sorted(p.name for p in job.saved.iterdir()) == ["scan-1.png", "scan-2.png"]


def test_read_only_original(store, docs):
    src = png(docs / "a.png")
    src.chmod(0o444)
    job, = convert(store, "bmp", src)
    assert job.status == "done" and not os.stat(src).st_mode & 0o222
    src.chmod(0o644)


def test_failed_check_is_reported(store, docs, monkeypatch):
    from converter.engines import images
    monkeypatch.setattr(images, "verify", lambda *a: False)
    job, = convert(store, "bmp", png(docs / "a.png"))
    assert job.result == "changed" and "Keep your original" in job.message


def test_removing_stops_the_work(store, docs):
    p = docs / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=40", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", p], check=True)
    store.add([p])
    f = settle(store)["a.mp4"]
    store.start([(f.id, "webm")])
    job = next(iter(store.jobs.values()))
    time.sleep(0.7)
    store.remove([f.id])
    end = time.time() + 5
    while f.folder.exists() and time.time() < end:
        time.sleep(0.05)
    assert job.status == "stopped" and not f.folder.exists() and p.exists() and not (docs / "Converted").exists()


def test_api(store, downloads, docs):
    came = []
    api = TestClient(create_app(store, downloads, "k", pick=lambda folder: [str(docs)] if folder else [], on_open=lambda: came.append(1)))
    assert api.get("/api/state").status_code == 403 and api.post("/api/open", json={"paths": []}).status_code == 403
    assert api.get("/").status_code == 200
    png(docs / "a.png")
    api.post("/api/pick", json={"folder": True}, headers=KEY)
    settle(store)
    api.post("/api/open", json={"paths": [str(png(docs / "b.png"))]}, headers=KEY)
    settle(store)
    assert came
    s = api.get("/api/state", headers=KEY).json()
    assert [f["name"] for f in s["files"]] == ["a.png", "b.png"]
    assert api.get(f"/api/state?files={s['filesVersion']}&jobs={s['jobsVersion']}&links={s['linksVersion']}", headers=KEY).json() == {}
    fid = s["files"][0]["id"]
    for body in ({}, {"items": [{"file": fid, "target": "mp3"}]}, {"items": [{"file": "no", "target": "x"}]}):
        assert api.post("/api/convert", json=body, headers=KEY).status_code == 400
    assert api.post("/api/convert", content=b"nope", headers=KEY).status_code == 400
    assert api.post("/api/nothing", json={}, headers=KEY).status_code == 400
    api.post("/api/convert", json={"items": [{"file": fid, "target": "webp"}]}, headers=KEY)
    settle(store)
    assert api.get("/api/state", headers=KEY).json()["jobs"][0]["name"] == "a.webp"


def test_second_copy_hands_its_files_over(store, downloads, docs, tmp_path):
    from converter.window import serve
    first = OnlyOne(tmp_path / "home")
    assert first.first
    second = subprocess.Popen([sys.executable, "-c", "import sys; from pathlib import Path; from converter.launch import OnlyOne\n"
                               "o = OnlyOne(Path(sys.argv[1])); assert not o.first; sys.exit(not o.hand_over(sys.argv[2:]))",
                               tmp_path / "home", png(docs / "é.png")], cwd=Path(__file__).parents[1])
    time.sleep(0.5)  # the first copy is still starting
    server, port = serve(create_app(store, downloads, "k"))
    first.announce(port, "k")
    assert second.wait(20) == 0
    assert list(settle(store)) == ["é.png"]
    server.should_exit = True
