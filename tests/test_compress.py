import json
import os
import subprocess
import time

import pytest
from PIL import Image
from starlette.testclient import TestClient

from converter.app import create_app
from converter.compress import Compress
from converter.core import ConversionError
from converter.detect import detect
from converter.downloads import Downloads
from converter.engines import av, compress
from converter.engines.compress import Facts, nice, plan
from converter.jobs import Desk, Store
from converter.prefs import History, Settings

MB = 1_000_000


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def video(path, size="1280x720", rate=30, seconds=4, *more):
    ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds},noise=alls=20:allf=t", "-f", "lavfi", "-i",
       f"anoisesrc=d={seconds}:c=pink:r=48000:a=0.3", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", *more, path)
    return path


def shrink(path, limit, tmp_path, tell=lambda s: None):
    fmt = detect(path, path.name)
    out = tmp_path / "out"
    out.mkdir()
    facts = compress.look(path, fmt)
    file, kind, result, note = compress.shrink(path, facts, limit, out, tell)
    assert file.stat().st_size <= limit and detect(file, file.name) == kind
    return file, kind, result, note


def test_plans():
    film = Facts("video", "mp4", 900 * MB, 600, 1920, 1080, 60, 192)
    seen = [plan(film, mb * MB) for mb in (800, 100, 10, 1)]
    assert [p.fits for p in seen] == [True, True, True, False]
    assert seen[0].text == "Stays 1080p"
    assert seen[0].height > seen[1].height > seen[2].height
    assert "10-minute video needs at least" in seen[3].text
    # The size it asks for is one that works.
    least = float(seen[3].text.split("at least ")[1].split(" MB")[0])
    assert plan(film, least * MB).fits
    talk = Facts("sound", "mp3", 90 * MB, 3600, sound=192)
    assert plan(talk, 50 * MB).sound == 96 and not plan(talk, 5 * MB).fits
    upright = Facts("video", "mp4", 90 * MB, 60, 1080, 1920, 30, 128)
    assert plan(upright, 80 * MB).text == "Stays 1080p"
    assert [nice(n) for n in (10 * MB, 9.51 * MB, 0.02 * MB, 12.3 * MB)] == ["10 MB", "9.6 MB", "0.1 MB", "13 MB"]


@pytest.mark.parametrize("limit", [2_000_000, 500_000, 120_000])
def test_video(tmp_path, limit):
    src, shares = video(tmp_path / "a.mp4", rate=60), []
    file, kind, result, note = shrink(src, limit, tmp_path, shares.append)
    assert kind == "mp4" and result == "lossy" and "720p" in note
    m = av.probe(file)
    assert [s["codec_name"] for s in m.video + m.audio] == ["h264", "aac"]
    assert abs(compress._seconds(file) - 4) < 0.2
    assert file.stat().st_size > limit * 0.6      # uses the room there is


def test_upright_video_with_extra_tracks(tmp_path):
    src = video(tmp_path / "a.mkv", "720x1280", 30, 3, "-map", "0:v", "-map", "1:a", "-map", "1:a")
    file, _, _, note = shrink(src, 150_000, tmp_path)
    v = av.probe(file).video[0]
    assert v["width"] < v["height"] < 1280 and "only the first sound track" in note


def test_sideways_phone_video_stays_upright(tmp_path):
    flat, src = video(tmp_path / "flat.mp4", seconds=2), tmp_path / "a.mp4"
    ff("-display_rotation", "90", "-i", flat, "-c", "copy", src)
    file, *_ = shrink(src, 120_000, tmp_path)
    v = av.probe(file).video[0]
    assert v["width"] < v["height"]


def test_recording_without_a_length(tmp_path):
    src = tmp_path / "a.webm"
    whole = video(tmp_path / "w.mp4", "640x360", 25, 2)
    data = subprocess.run(["ffmpeg", "-v", "error", "-i", str(whole), "-c:v", "libvpx", "-b:v", "2M", "-c:a", "libopus", "-live", "1", "-f", "webm", "-"],
                          check=True, capture_output=True).stdout
    src.write_bytes(data)
    assert compress._seconds(src) == 0
    shrink(src, 90_000, tmp_path)


def test_moving_gif_becomes_video(tmp_path):
    src = tmp_path / "a.gif"
    ff("-f", "lavfi", "-i", "testsrc2=s=321x241:r=10:d=2", src)
    file, kind, *_ = shrink(src, 60_000, tmp_path)
    assert kind == "mp4" and not av.probe(file).audio


def test_sound(tmp_path):
    wav, mp3 = tmp_path / "a.wav", tmp_path / "a.mp3"
    ff("-f", "lavfi", "-i", "sine=d=20:r=44100", "-ac", "2", wav)
    assert shrink(wav, 2 * MB, tmp_path)[1:] == ("flac", "lossless", "Every sample kept")
    ff("-f", "lavfi", "-i", "anoisesrc=d=20:c=pink:r=44100", "-ac", "2", wav)
    (tmp_path / "out").rename(tmp_path / "first")
    assert shrink(wav, 200_000, tmp_path)[1:3] == ("m4a", "lossy")
    ff("-i", wav, "-b:a", "320k", "-metadata", "title=Hi", mp3)
    (tmp_path / "out").rename(tmp_path / "second")
    file, kind, *_ = shrink(mp3, 90_000, tmp_path)
    assert kind == "mp3" and "TAG:title=Hi" in subprocess.run(["ffprobe", "-v", "error", "-show_format", file], capture_output=True, text=True).stdout


def noisy(mode, size):
    channels = len(mode)
    small = Image.frombytes(mode, (size[0] // 4, size[1] // 4), os.urandom(size[0] // 4 * (size[1] // 4) * channels))
    return small.resize(size, Image.Resampling.BICUBIC)


@pytest.mark.parametrize("limit", [300_000, 40_000, 3_000])
def test_photo(tmp_path, limit):
    src = tmp_path / "a.jpg"
    im = noisy("RGB", (1600, 1200))
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "Camera"
    im.save(src, quality=98, exif=exif)
    file, kind, result, note = shrink(src, limit, tmp_path)
    out = Image.open(file)
    assert kind == "jpg" and result == "lossy" and out.height > out.width   # turned the right way up
    assert out.getexif().get(0x010F) == "Camera" and file.stat().st_size > limit * 0.6


def test_pictures_that_fit_exactly_and_see_through_ones(tmp_path):
    bmp, png = tmp_path / "a.bmp", tmp_path / "a.png"
    Image.new("RGB", (900, 900), "teal").save(bmp)
    assert shrink(bmp, 100_000, tmp_path)[1:3] == ("png", "lossless")
    noisy("RGBA", (800, 800)).save(png)
    (tmp_path / "out").rename(tmp_path / "first")
    file, kind, result, _ = shrink(png, 50_000, tmp_path)
    assert (kind, result) == ("webp", "lossy") and Image.open(file).mode == "RGBA"


def test_deep_picture(tmp_path):
    src = tmp_path / "a.png"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x480,noise=alls=40,format=rgb48be", "-frames:v", "1", src)
    assert shrink(src, 60_000, tmp_path)[1] == "jpg"


@pytest.fixture
def app(tmp_path):
    settings = Settings(tmp_path)
    history = History(tmp_path, settings)
    store, small = Store(tmp_path / "work"), Compress(tmp_path / "small", 2, settings, history)
    downloads = Downloads(tmp_path, settings, history)
    desk = Desk(convert=store, compress=small)
    api = TestClient(create_app(store, downloads, "k", desk=desk, pick=lambda folder: [str(tmp_path / "docs")]), headers={"X-Key": "k"})
    yield api, desk, small, history
    downloads.close()
    desk.close()


def wait(small, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        if all(f.ready for f in small.files.values()) and not small.busy():
            return {f["name"]: f for f in small.view()["files"]}
        time.sleep(0.05)
    raise AssertionError("too slow")


def test_through_the_app(app, tmp_path):
    api, desk, small, history = app
    docs = tmp_path / "docs"
    docs.mkdir()
    video(docs / "Été.mp4", "640x360", 30, 3)
    noisy("RGB", (1000, 800)).save(docs / "p.jpg", quality=97)
    Image.new("RGB", (9, 9)).save(docs / "tiny.png")
    (docs / "notes.txt").write_text("hello")
    before = {p.name: p.read_bytes() for p in docs.iterdir()}
    post = lambda name, **body: api.post(f"/api/{name}", json=body)
    post("page", page="compress")
    post("pick", folder=True)
    assert not desk.stores["convert"].files
    assert post("limit", megabytes=0).status_code == 400
    assert post("limit", megabytes=0.1).status_code == 200
    rows = wait(small)
    assert {n: (r["state"], r["todo"]) for n, r in rows.items()} == {
        "Été.mp4": ("go", True), "p.jpg": ("go", True), "tiny.png": ("small", False), "notes.txt": ("", False)}
    assert rows["tiny.png"]["text"] == "Already under 0.1 MB" and "Only videos" in rows["notes.txt"]["error"]
    post("compress")
    rows = wait(small)
    done = rows["Été.mp4"]["job"]
    assert done["status"] == "done" and done["size"] <= 100_000 and done["name"] == "Été (under 0.1 MB).mp4"
    assert (docs / "Converted" / "p (under 0.1 MB).jpg").stat().st_size <= 100_000
    assert {p.name: p.read_bytes() for p in docs.iterdir() if p.is_file()} == before
    assert {i["what"] for i in history.view()} == {"compressed"}
    # Nothing left to do, until the size changes.
    assert not any(r["todo"] for r in rows.values())
    seen = api.get("/api/state").json()
    assert "small" not in api.get("/api/state", params={"small": seen["smallVersion"]}).json()
    post("limit", megabytes=0.2)
    assert wait(small)["p.jpg"]["todo"] and json.loads((tmp_path / "settings.json").read_text())["limit"] == 0.2
    post("remove", page="compress")
    assert not small.files


def test_stopping(app, tmp_path):
    api, desk, small, _ = app
    src = video(tmp_path / "long.mp4", "1920x1080", 30, 12)
    small.set_limit(1)
    small.add([src])
    wait(small)
    small.begin()
    end = time.time() + 20
    while time.time() < end and not any(j.share > 0 for j in small.jobs.values()):
        time.sleep(0.05)
    assert desk.busy() and any(j.share > 0 for j in small.jobs.values())
    folder = next(iter(small.files.values())).folder
    small.remove()
    end = time.time() + 10
    while folder.exists() and time.time() < end:
        time.sleep(0.05)
    assert not folder.exists() and not (tmp_path / "Converted").exists()
    assert src.exists()
