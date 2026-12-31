import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from converter.core import ConversionError, magick
from converter.detect import detect
from converter.engines import images

RNG = np.random.default_rng(1)


def noise(mode="RGB", size=(61, 47)):
    w, h = size
    n = len(Image.new(mode, (1, 1)).getbands())
    a = RNG.integers(0, 256, (h, w, n), np.uint8)
    return Image.fromarray(a.squeeze() if n == 1 else a, mode) if mode != "1" else Image.fromarray(a[:, :, 0]).convert("1")


def check(p, fmt, tmp_path):
    good = []
    for t in images.targets(p, fmt):
        d = tmp_path / f"o_{t.id}"
        d.mkdir(exist_ok=True)
        outs = images.convert(p, fmt, t.id, d)
        assert detect(outs[0], outs[0].name) == t.id
        if t.lossless:
            assert images.verify(p, fmt, t.id, outs), t.id
            good.append(t.id)
    return set(good)


BASE = {"png", "webp", "tiff", "jxl", "jp2"}


@pytest.mark.parametrize("mode,expected", [
    ("RGB", BASE | {"bmp", "tga", "ppm", "pdf"}), ("L", BASE | {"bmp", "tga", "ppm", "pdf", "gif"}),
    ("RGBA", BASE | {"tga"}), ("LA", BASE | {"tga"}), ("1", BASE | {"bmp", "tga", "ppm", "pdf", "gif"})])
def test_png_sources(tmp_path, mode, expected):
    p = tmp_path / "a.png"
    noise(mode).save(p)
    got = check(p, "png", tmp_path)
    assert got - {"gif"} == expected - {"png", "gif"}


def test_palette_with_transparency(tmp_path):
    p = tmp_path / "a.png"
    im = Image.fromarray(RNG.integers(0, 9, (40, 40), np.uint8), "P")
    im.putpalette([v for i in range(9) for v in (i * 20, 255 - i, i)])
    im.save(p, transparency=3)
    assert "gif" in check(p, "png", tmp_path)


def test_16_bit_colour_is_not_cut(tmp_path):
    p = tmp_path / "a.png"
    subprocess.run([magick(), "-size", "50x50", "gradient:#123456789abc-#fedcba987654", "-depth", "16",
                    "-define", "png:bit-depth=16", "-define", "png:color-type=2", p], check=True)
    assert images.inspect(p, "png").deep
    assert check(p, "png", tmp_path) == {"tiff"}
    assert images.inspect(tmp_path / "o_tiff/out.tif", "tiff").deep


def test_16_bit_grey(tmp_path):
    p = tmp_path / "a.png"
    Image.fromarray(RNG.integers(0, 65536, (40, 50), np.uint16)).save(p)
    assert check(p, "png", tmp_path) == {"tiff"}


def test_deep_jp2_and_ppm(tmp_path):
    p = tmp_path / "a.ppm"
    p.write_bytes(b"P6\n# hi\n4 4\n65535\n" + RNG.bytes(96))
    assert images.inspect(p, "ppm").deep
    assert check(p, "ppm", tmp_path) == {"png", "tiff"}


def test_depth_of_8_bit_outputs(tmp_path):
    im = noise()
    for t, opts in (("jxl", {"lossless": True}), ("jp2", {}), ("avif", {}), ("heic", {}), ("tiff", {})):
        p = tmp_path / f"a.{t}"
        im.save(p, images.SAVE_AS.get(t, t.upper()), **opts)
        assert not images.inspect(p, t).deep, t


def test_photo_rotation(tmp_path):
    p = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "Cam"
    noise().save(p, exif=exif, quality=90)
    assert {"png", "webp", "tiff", "bmp", "pdf"} <= check(p, "jpg", tmp_path)
    out = Image.open(tmp_path / "o_png/out.png")
    assert out.size == (47, 61) and out.getexif().get(0x0112) is None and out.getexif()[0x010F] == "Cam"


def test_cmyk(tmp_path):
    p = tmp_path / "a.jpg"
    noise("CMYK").save(p)
    assert check(p, "jpg", tmp_path) == {"tiff"}


def test_colour_profile(tmp_path):
    p = tmp_path / "a.png"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    noise().save(p, icc_profile=icc)
    got = check(p, "png", tmp_path)
    assert "bmp" not in got and "tiff" in got
    assert Image.open(tmp_path / "o_webp/out.webp").info["icc_profile"] == icc


@pytest.mark.parametrize("fmt", ["gif", "png", "webp"])
def test_animation_keeps_frames_and_times(tmp_path, fmt):
    p = tmp_path / f"a.{fmt}"
    frames = []
    for i in range(5):
        im = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
        im.paste((i * 50, 20, 200, 255), (i * 5, 5, i * 5 + 10, 20))
        frames.append(im)
    opts = {"lossless": True} if fmt == "webp" else {"disposal": 2} if fmt == "gif" else {}
    frames[0].save(p, save_all=True, append_images=frames[1:], duration=[100, 200, 100, 50, 300], loop=0, **opts)
    assert check(p, fmt, tmp_path) == {"gif", "png", "webp"} - {fmt}
    assert len(list((tmp_path / "o_jpg").glob("*.jpg"))) == 5


def test_multipage_tiff(tmp_path):
    p = tmp_path / "a.tif"
    a, b = noise(), noise()
    a.save(p, save_all=True, append_images=[b])
    got = check(p, "tiff", tmp_path)
    assert {"png", "pdf", "webp"} <= got and "gif" not in got
    assert len(list((tmp_path / "o_png").glob("*.png"))) == 2


def test_svg(tmp_path):
    p = tmp_path / "a.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"><rect width="9" height="9"/></svg>')
    assert detect(p, "a.svg") == "svg"
    assert check(p, "svg", tmp_path) == set()
    assert Image.open(tmp_path / "o_png/out.png").size == (40, 20)


def test_psd_and_damaged(tmp_path):
    p = tmp_path / "a.psd"
    subprocess.run([magick(), "-size", "20x20", "xc:red", p], check=True)
    assert detect(p, "a.psd") == "psd"
    check(p, "psd", tmp_path)
    good = tmp_path / "g.png"
    noise().save(good)
    bad = tmp_path / "bad.png"
    bad.write_bytes(good.read_bytes()[:900])
    with pytest.raises(ConversionError):
        images.targets(bad, "png")


def test_verify_notices_one_changed_pixel(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.bmp"
    im = noise()
    im.save(a)
    im.putpixel((3, 3), (1, 2, 3))
    im.save(b)
    assert not images.verify(a, "png", "bmp", [b])


def test_very_detailed_photo_saves_in_every_format(tmp_path):
    p = tmp_path / "a.png"
    noise(size=(900, 700)).save(p)
    assert "jpg" in {t.id for t in images.targets(p, "png")}
    check(p, "png", tmp_path)
