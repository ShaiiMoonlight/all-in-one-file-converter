import io
import subprocess
import time

import pytest
from PIL import Image
from starlette.testclient import TestClient

from converter import thumbs
from converter.app import create_app
from converter.core import on_progress
from converter.downloads import Downloads
from converter.engines import av
from converter.jobs import Store
from converter.prefs import History, Settings


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def open_(data):
    return Image.open(io.BytesIO(data)).convert("RGB")


def test_pictures_are_small_upright_and_opaque(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6   # lying on its side
    Image.new("RGB", (900, 300), "red").save(tmp_path / "a.jpg", exif=exif)
    assert open_(thumbs.picture(tmp_path / "a.jpg", "jpg", 640)).size == (213, 640)
    Image.new("RGBA", (20, 10), (0, 0, 0, 0)).save(tmp_path / "b.png")
    clear = open_(thumbs.picture(tmp_path / "b.png", "png", 640))
    assert clear.size == (20, 10) and clear.getpixel((5, 5)) == (255, 255, 255)
    Image.new("I;16", (8, 8), 65535).save(tmp_path / "c.png")
    assert open_(thumbs.picture(tmp_path / "c.png", "png", 640)).getpixel((4, 4)) == (255, 255, 255)
    (tmp_path / "d.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="#00f"/></svg>')
    assert open_(thumbs.picture(tmp_path / "d.svg", "svg", 640)).size == (640, 640)


def test_videos_and_sound_have_pictures(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "color=red:s=800x400:d=0.4", tmp_path / "short.mp4")   # over before the usual moment
    im = open_(thumbs.picture(tmp_path / "short.mp4", "mp4", 640))
    assert im.size == (640, 320) and im.getpixel((9, 9))[0] > 200
    ffmpeg("-f", "lavfi", "-i", "sine=d=1", tmp_path / "s.wav")
    assert Image.open(io.BytesIO(thumbs.picture(tmp_path / "s.wav", "wav", 640))).size == (640, 320)


@pytest.fixture
def app(tmp_path):
    settings, store = Settings(tmp_path), Store(tmp_path / "work")
    downloads = Downloads(tmp_path, settings, History(tmp_path, settings))
    yield store, TestClient(create_app(store, downloads, "k"), base_url="http://127.0.0.1")
    downloads.close()
    store.close()


def test_pictures_need_the_key_and_a_file_that_is_there(app, tmp_path):
    store, client = app
    Image.new("RGB", (9, 9), "red").save(tmp_path / "a.png")
    (tmp_path / "a.csv").write_text("a,b\n1,2\n")
    (tmp_path / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    store.add([tmp_path / "a.png", tmp_path / "a.csv", tmp_path / "broken.png"])
    end = time.time() + 20
    while not all(f.ready for f in store.files.values()) and time.time() < end:
        time.sleep(0.02)
    files = {f.origin.name: f for f in store.files.values()}
    good, other, broken = files["a.png"], files["a.csv"], files["broken.png"]
    assert good.view()["picture"] and not other.view()["picture"]
    assert client.get(f"/thumb/k/convert/{good.id}/640").headers["content-type"] == "image/jpeg"
    assert client.get(f"/thumb/wrong/convert/{good.id}/640").status_code == 403
    for path in (f"convert/{other.id}", f"convert/{broken.id}", "convert/nothing", f"nowhere/{good.id}"):
        assert client.get(f"/thumb/k/{path}/640").status_code == 404
    assert client.get(f"/thumb/k/convert/{good.id}/99999").status_code == 200   # never larger than the largest
    assert sorted(p.name for p in good.folder.glob("thumb-*")) == ["thumb-1600", "thumb-640"]


def test_converting_says_how_far_it_is(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=640x360:d=8:r=30", "-c:v", "mjpeg", tmp_path / "a.avi")
    said = []
    token = on_progress.set(said.append)
    try:
        av.convert(tmp_path / "a.avi", "avi", "webm", tmp_path)
    finally:
        on_progress.reset(token)
    assert said and said == sorted(said) and all(0 <= s <= 1 for s in said)


def test_look_settings(tmp_path):
    s = Settings(tmp_path)
    assert s["glass"] is True and s["view"] == "auto"
