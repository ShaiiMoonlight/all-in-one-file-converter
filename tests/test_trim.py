import subprocess
import time

import pytest
from starlette.testclient import TestClient

from converter.app import create_app
from converter.detect import detect
from converter.engines import av, trim
from converter.downloads import Downloads
from converter.engines.compress import _seconds
from converter.jobs import Desk, Store
from converter.prefs import History, Settings
from converter.trim import Trim


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


CLIP = ["-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=12", "-f", "lavfi", "-i", "anoisesrc=d=12:c=pink:r=48000:a=0.4:seed=4"]   # this seed leaves two scraps in a.mpg


def cut(src, start, end, exact, tmp_path):
    fmt, out = detect(src, src.name), tmp_path / "out"
    out.mkdir(exist_ok=True)
    return trim.cut(src, fmt, trim.look(src, fmt), start, end, exact, out)


def dots(path, at):
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-pix_fmt", "rgb24",
                           "-f", "rawvideo", "-"], check=True, capture_output=True).stdout


def far(a, b):
    assert len(a) == len(b)
    return sum(abs(x - y) for x, y in zip(a[::7], b[::7])) / len(a[::7])


X264 = ["-c:v", "libx264", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-bf", "3", "-pix_fmt", "yuv420p"]


@pytest.mark.parametrize("name,codecs", [
    ("a.mp4", [*X264, "-c:a", "aac"]), ("a.mkv", [*X264, "-c:a", "libopus"]), ("a.mov", [*X264, "-c:a", "aac"]),
    ("a.ts", [*X264, "-c:a", "aac"]), ("a.webm", ["-c:v", "libvpx-vp9", "-g", "50", "-deadline", "realtime", "-c:a", "libopus"]),
    ("a.avi", ["-c:v", "mpeg4", "-g", "50", "-q:v", "3", "-c:a", "libmp3lame"]),
    ("a.mpg", ["-c:v", "mpeg2video", "-g", "15", "-q:v", "3", "-c:a", "mp2"]),
    ("a.wmv", ["-c:v", "wmv2", "-g", "50", "-q:v", "3", "-c:a", "wmav2"])])
def test_video_copied(tmp_path, name, codecs):
    src = tmp_path / name
    ff(*CLIP, *codecs, src)
    at = trim.cut_point(src, 5.2)
    assert 0 < at <= 5.2 and 5.2 - at < 2.1
    out, kind, result, note = cut(src, 5.2, 9, True, tmp_path)
    assert (kind, result) == (detect(src, name), "lossless"), note
    assert detect(out, out.name) == kind and "early" in note
    # (an MPEG file doesn't hold its length, so that one is an estimate)
    assert abs(_seconds(out) - (9 - at)) < (1 if kind == "mpg" else 0.4)
    # It really starts there: the same picture as the original has at that moment.
    begin = trim._begins(out)
    assert far(dots(out, 0), dots(src, at)) < 3, (at, begin)


@pytest.mark.parametrize("name,codecs", [("a.mkv", [*X264, "-c:a", "libopus"]),
                                         ("a.avi", ["-c:v", "mpeg4", "-g", "50", "-bf", "2", "-q:v", "3", "-c:a", "libmp3lame"])])
def test_video_from_near_the_beginning_and_later(tmp_path, name, codecs):
    src = tmp_path / name
    ff(*CLIP, *codecs, src)
    assert cut(src, 0.87, 3.65, True, tmp_path)[2] == "lossless"
    assert cut(src, 5, 9, True, tmp_path)[2] == "lossless" and 5 - trim.cut_point(src, 5) < 2.1


def test_start_on_a_whole_picture_or_at_zero(tmp_path):
    src = tmp_path / "a.mp4"
    ff(*CLIP, *X264, "-c:a", "aac", src)
    assert trim.cut_point(src, 4) == pytest.approx(4, abs=0.01) and trim.cut_point(src, 0) == 0
    assert trim.cut_point(src, 3.98) == pytest.approx(2, abs=0.01)
    assert "early" not in cut(src, 4, 8, True, tmp_path)[3]
    out, *_ = cut(src, 0, 3, True, tmp_path)
    assert abs(_seconds(out) - 3) < 0.2


def test_video_to_the_split_second(tmp_path):
    src = tmp_path / "a.mp4"
    ff(*CLIP, *X264, "-c:a", "aac", src)
    out, kind, result, _ = cut(src, 5.2, 9, False, tmp_path)
    assert (kind, result) == ("mp4", "lossy") and abs(_seconds(out) - 3.8) < 0.1
    assert far(dots(out, 0), dots(src, 5.2)) < 3


@pytest.mark.parametrize("name,codec,sharp", [
    ("a.wav", ["-c:a", "pcm_s16le"], True), ("a.flac", ["-c:a", "flac"], True), ("a.m4a", ["-c:a", "alac"], True),
    ("a.wv", ["-c:a", "wavpack"], True), ("b.wav", ["-c:a", "pcm_f32le"], True), ("a.mp3", ["-b:a", "192k"], False),
    ("b.m4a", ["-c:a", "aac"], False), ("a.ogg", ["-c:a", "libvorbis"], False), ("a.opus", ["-c:a", "libopus"], False)])
def test_sound(tmp_path, name, codec, sharp):
    src = tmp_path / name
    ff("-f", "lavfi", "-i", "anoisesrc=d=12:c=pink:r=48000:a=0.4", "-ac", "2", *codec, "-metadata", "title=Hi", src)
    out, kind, result, note = cut(src, 3.217, 7.5, True, tmp_path)
    assert result == "lossless" and kind == detect(src, name), note
    assert abs(_seconds(out) - 4.283) < (0.001 if sharp else 0.12)
    assert note == ("Every sample kept" if sharp else "Sound copied untouched")


def test_cover_picture_stays(tmp_path):
    art, src = tmp_path / "art.png", tmp_path / "a.mp3"
    ff("-f", "lavfi", "-i", "testsrc2=s=90x90", "-frames:v", "1", art)
    ff("-f", "lavfi", "-i", "sine=d=9", "-i", art, "-map", "0", "-map", "1", "-c:v", "copy", "-disposition:v", "attached_pic", src)
    assert av.probe(cut(src, 2, 5, True, tmp_path)[0]).cover


def test_pictures_for_the_timeline(tmp_path):
    clip, song = tmp_path / "a.mp4", tmp_path / "a.mp3"
    ff(*CLIP, *X264, clip)
    ff("-f", "lavfi", "-i", "sine=d=9", song)
    strip = trim.strip(clip, trim.look(clip, "mp4"))
    assert len(strip) == 12 and all(s.startswith("data:image/jpeg;base64,") for s in strip) and len(set(strip)) == 12
    assert trim.strip(song, trim.look(song, "mp3"))[0].startswith("data:image/png;base64,")


def test_through_the_app(tmp_path):
    settings = Settings(tmp_path)
    history = History(tmp_path, settings)
    page, downloads = Trim(tmp_path / "trim", 2, settings, history), Downloads(tmp_path, settings, history)
    desk = Desk(convert=Store(tmp_path / "work"), trim=page)
    clip, note = tmp_path / "Fête.mp4", tmp_path / "a.txt"
    ff(*CLIP, *X264, "-c:a", "aac", clip)
    note.write_text("hi")
    before = clip.read_bytes()
    api = TestClient(create_app(desk.stores["convert"], downloads, "k", desk=desk, pick=lambda folder: [clip, note]), headers={"X-Key": "k"})
    post = lambda name, **body: api.post(f"/api/{name}", json=body)

    def rows():
        end = time.time() + 30
        while time.time() < end and (page.busy() or not all(f.ready for f in page.files.values())):
            time.sleep(0.05)
        return {f["name"]: f for f in page.view()}
    try:
        post("page", page="trim")
        post("pick")
        seen = rows()
        assert "Only videos and sound" in seen["a.txt"]["error"] and seen["Fête.mp4"]["video"]
        fid = seen["Fête.mp4"]["id"]
        # The player reads the file in pieces, and only with the key.
        part = api.get(f"/play/k/{fid}", headers={"Range": "bytes=10-19"})
        assert part.status_code == 206 and part.content == before[10:20] and part.headers["content-type"] == "video/mp4"
        assert api.get(f"/play/x/{fid}").status_code == 403 and api.get("/play/k/nope").status_code == 404
        assert len(api.get("/api/strip", params={"id": fid}).json()["pictures"]) == 12
        assert api.get("/api/frame", params={"id": fid, "at": 3}).json()["pictures"][0].startswith("data:image/jpeg")
        assert post("cut-point", file=fid, start=5).json()["at"] == pytest.approx(4, abs=0.01)
        assert post("trim", file=fid, start=5, end=2, exact=True).status_code == 400
        post("trim", file=fid, start=4, end=8, exact=True)
        assert rows()["Fête.mp4"]["job"] | {"id": 0, "share": 1} == {
            "id": 0, "status": "done", "share": 1, "result": "lossless", "message": "Picture and sound copied untouched",
            "cut": (4, 8, True), "name": "Fête (trimmed).mp4"}
        post("trim", file=fid, start=4, end=8, exact=False)
        assert rows()["Fête.mp4"]["job"]["name"] == "Fête (trimmed) (2).mp4"
        assert clip.read_bytes() == before and {i["what"] for i in history.view()} == {"trimmed"}
        post("remove", page="trim", ids=[fid])
        assert fid not in page.files and not page.strips
    finally:
        downloads.close()
        desk.close()
