import subprocess

import pytest

from converter.core import ConversionError
from converter.detect import detect
from converter.engines import av


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


SOUND = ["-f", "lavfi", "-i", "anoisesrc=d=1:c=pink:r=44100:a=0.8,aformat=channel_layouts=stereo"]
PICTURE = ["-f", "lavfi", "-i", "testsrc2=s=160x120:r=25:d=1"]


def check(p, fmt, tmp_path):
    assert detect(p, p.name) == fmt
    good = set()
    for t in av.targets(p, fmt):
        d = tmp_path / f"o_{t.id}"
        d.mkdir()
        outs = av.convert(p, fmt, t.id, d)
        assert detect(outs[0], outs[0].name) == t.id
        if t.lossless:
            assert av.verify(p, fmt, t.id, outs), t
            good.add(t.id)
    return good


@pytest.mark.parametrize("codec,expected", [
    ("pcm_u8", {"flac", "wv", "m4a", "mka"}), ("pcm_s16le", {"flac", "wv", "m4a", "aiff", "mka"}),
    ("pcm_s24le", {"flac", "wv", "m4a", "aiff", "mka"}), ("pcm_s32le", {"wv", "aiff", "mka"}),
    ("pcm_f32le", {"wv", "mka"})])
def test_wav(tmp_path, codec, expected):
    p = tmp_path / "a.wav"
    ff(*SOUND, "-c:a", codec, p)
    assert check(p, "wav", tmp_path) == expected


def test_mp3_to_flac_is_not_called_lossless(tmp_path):
    p = tmp_path / "a.mp3"
    ff(*SOUND, "-metadata", "title=Hi", p)
    assert check(p, "mp3", tmp_path) == {"wav", "wv", "mka"}


def test_flac_with_cover_and_tags(tmp_path):
    p, plain, art = tmp_path / "a.flac", tmp_path / "plain.wav", tmp_path / "art.png"
    ff(*SOUND, plain)
    ff("-f", "lavfi", "-i", "color=red:s=50x50:d=1", "-frames:v", "1", art)
    ff("-i", plain, "-i", art, "-map", "0:a", "-map", "1:v", "-c:v", "copy",
       "-disposition:v", "attached_pic", "-metadata", "title=Hi", p)
    assert check(p, "flac", tmp_path) == {"wav", "wv", "m4a", "aiff", "mka"}
    assert av.probe(tmp_path / "o_m4a/out.m4a").cover and av.probe(tmp_path / "o_mp3/out.mp3").cover
    tags = subprocess.run(["ffprobe", "-v", "error", "-show_format", tmp_path / "o_m4a/out.m4a"],
                          capture_output=True, text=True).stdout
    assert "title=Hi" in tags


def test_aac_and_opus_copy(tmp_path):
    p = tmp_path / "a.m4a"
    ff(*SOUND, "-c:a", "aac", p)
    assert check(p, "m4a", tmp_path) == {"wav", "wv", "mka"}


def test_mov_with_pcm_and_rotation(tmp_path):
    flat, p = tmp_path / "flat.mov", tmp_path / "a.mov"
    ff(*PICTURE, *SOUND, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-bf", "2", "-c:a", "pcm_s16le", flat)
    ff("-display_rotation", "90", "-i", flat, "-c", "copy", p)
    good = check(p, "mov", tmp_path)
    assert "mp4" in good
    print(good)


@pytest.mark.parametrize("name,fmt,args,expected", [
    ("a.mkv", "mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], {"mp4", "mov"}),
    ("a.webm", "webm", ["-c:v", "libvpx-vp9" if av._has_encoder("libvpx-vp9") else "libsvtav1", "-c:a", "libopus"], {"mkv", "mp4"}),
    ("a.avi", "avi", ["-c:v", "mpeg4", "-c:a", "libmp3lame"], {"mkv", "mp4", "mov"}),
    ("a.ts", "ts", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], {"mkv", "mp4", "mov"}),
    ("b.mp4", "mp4", ["-c:v", "libx265", "-x265-params", "log-level=error", "-c:a", "aac"], {"mkv", "mov"}),
    ("a.mpg", "mpg", ["-c:v", "mpeg2video", "-c:a", "mp2"], {"mkv"}),
    ("a.wmv", "wmv", [], {"mkv"})])
def test_video(tmp_path, name, fmt, args, expected):
    p = tmp_path / name
    ff(*PICTURE, *SOUND, *args, p)
    assert check(p, fmt, tmp_path) == expected


def test_silent_video_and_subtitles(tmp_path):
    p = tmp_path / "a.mp4"
    ff(*PICTURE, "-pix_fmt", "yuv420p", p)
    assert check(p, "mp4", tmp_path) == {"mkv", "mov"}
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
    q = tmp_path / "b.mkv"
    ff("-i", p, "-i", srt, "-c:v", "copy", q)
    assert not any(t.lossless for t in av.targets(q, "mkv"))


def test_gif(tmp_path):
    p = tmp_path / "a.gif"
    ff("-f", "lavfi", "-i", "testsrc2=s=161x121:r=10:d=1", p)
    assert check(p, "gif", tmp_path) == set()


def test_verify_notices_different_sound(tmp_path):
    a, b = tmp_path / "a.wav", tmp_path / "b.flac"
    ff(*SOUND, a)
    ff("-i", a, "-af", "volume=0.99", "-sample_fmt", "s16", b)
    assert not av.verify(a, "wav", "flac", [b])


def test_empty_sound_never_passes(tmp_path):
    p = tmp_path / "a.wav"
    ff("-f", "lavfi", "-i", "anullsrc=d=1", "-frames:a", "0", p)
    with pytest.raises(ConversionError):
        av.verify(p, "wav", "wav", [p])
