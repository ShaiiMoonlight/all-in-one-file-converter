import io, json, struct, subprocess, tarfile, zipfile, gzip
from pathlib import Path

import numpy as np
import pytest
import trimesh
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from converter.core import ConversionError
from converter.detect import detect
from converter.engines import archives, data, fonts, models, subtitles


def roundtrip(engine, src: Path, fmt, tmp_path):
    """Convert to every target the engine calls lossless, and check each one."""
    done = []
    for t in engine.targets(src, fmt):
        out = tmp_path / f"o_{t.id}"
        out.mkdir()
        outs = engine.convert(src, fmt, t.id, out)
        assert outs[0].stat().st_size
        assert detect(outs[0], outs[0].name) == t.id
        if t.lossless:
            assert engine.verify(src, fmt, t.id, outs), t.id
            done.append(t.id)
    return done


def write(tmp_path, name, content):
    p = tmp_path / name
    p.write_bytes(content.encode() if isinstance(content, str) else content)
    return p


def kinds(engine, p, fmt):
    return {t.id: t.lossless for t in engine.targets(p, fmt)}


# --- data ---

def test_csv_is_lossless_and_keeps_awkward_cells(tmp_path):
    p = write(tmp_path, "a.csv", 'id,note\n007,"a, ""b""\nc"\n1.10,=1+1\n')
    assert set(roundtrip(data, p, "csv", tmp_path)) >= {"json", "tsv", "xlsx", "yaml", "jsonl"}
    assert json.loads((tmp_path / "o_json/out.json").read_text())[0]["id"] == "007"


def test_csv_with_uneven_rows_and_semicolons(tmp_path):
    assert "json" in roundtrip(data, write(tmp_path, "a.csv", "a;b\n1;2;3\n\n4;5\n"), "csv", tmp_path)


def test_json_types_decide(tmp_path):
    k = kinds(data, write(tmp_path, "a.json", '[{"a":1,"b":null}]'), "json")
    assert k["yaml"] and k["jsonl"] and not k["csv"] and "toml" not in k


@pytest.mark.parametrize("text", ['{"a":1,"a":2}', '{"a":0.12345678901234567890123}'])
def test_json_already_lossy_on_reading(tmp_path, text):
    assert not any(kinds(data, write(tmp_path, "a.json", text), "json").values())


@pytest.mark.parametrize("text", ["a: 1 # why\n", "a: &x [1]\nb: *x\n", "a: 1\na: 2\n", "a: 2020-01-01\n",
                                  "1: x\n", "--- 1\n--- 2\n"])
def test_yaml_losses_are_noticed(tmp_path, text):
    assert not kinds(data, write(tmp_path, "a.yaml", text), "yaml")["json"]


def test_yaml_plain_is_lossless(tmp_path):
    assert "json" in roundtrip(data, write(tmp_path, "a.yaml", 'a: "yes"\nb: [1, 2.5, null]\n'), "yaml", tmp_path)


def test_yaml_bomb_is_refused(tmp_path):
    lines = ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"] + [
        f"a{i}: &a{i} [{','.join([f'*a{i-1}'] * 10)}]" for i in range(1, 10)]
    with pytest.raises(ConversionError):
        data.targets(write(tmp_path, "a.yaml", "\n".join(lines)), "yaml")


def test_bad_json_message(tmp_path):
    with pytest.raises(ConversionError, match="valid JSON"):
        data.targets(write(tmp_path, "a.json", "{nope"), "json")


def test_xml(tmp_path):
    p = write(tmp_path, "a.xml", '<r x="1"><i>a</i><i>b</i></r>')
    assert not any(kinds(data, p, "xml").values())
    data.convert(p, "xml", "json", tmp_path)
    assert json.loads((tmp_path / "out.json").read_text()) == {"r": {"@x": "1", "i": ["a", "b"]}}


# --- subtitles ---

def test_srt(tmp_path):
    p = write(tmp_path, "a.srt", "1\n00:00:01,234 --> 00:00:02,000\n<i>Tom & Jerry</i>\nline 2\n\n2\n01:00:03,000 --> 01:00:04,000\nend\n")
    assert roundtrip(subtitles, p, "srt", tmp_path) == ["vtt"]
    assert "&amp;" in (tmp_path / "o_vtt/out.vtt").read_text()


def test_styled_subtitles_are_lossy(tmp_path):
    p = write(tmp_path, "a.srt", "1\n00:00:01,000 --> 00:00:02,000\n<font color=red>x</font>\n")
    assert not kinds(subtitles, p, "srt")["vtt"]
    p = write(tmp_path, "a.vtt", "WEBVTT\n\n00:01.000 --> 00:02.000 align:start\nx\n")
    assert not kinds(subtitles, p, "vtt")["srt"]


# --- archives ---

def test_archives(tmp_path):
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("dir/héllo.txt", "x" * 5000)
        z.writestr("empty.bin", b"")
    assert len(roundtrip(archives, p, "zip", tmp_path)) == 6


def test_verify_notices_missing_file(tmp_path):
    for name, members in (("a.zip", "ab"), ("b.zip", "a")):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            for m in members:
                z.writestr(m, m)
    assert not archives.verify(tmp_path / "a.zip", "zip", "zip", [tmp_path / "b.zip"])


def test_comic_and_gz(tmp_path):
    p = tmp_path / "a.cbz"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("1.jpg", b"x")
    assert detect(p, "a.cbz") == "cbz"
    assert {t.id for t in archives.targets(p, "cbz")} == {"cb7", "cbt"}
    g = write(tmp_path, "a.txt.gz", gzip.compress(b"hello" * 100))
    assert detect(g, g.name) == "gz"
    assert roundtrip(archives, g, "gz", tmp_path) == ["bz2", "xz"]


def test_damaged_archive(tmp_path):
    g = write(tmp_path, "a.gz", gzip.compress(bytes(range(256)) * 50)[:80])
    with pytest.raises(ConversionError):
        archives.convert(g, "gz", "xz", tmp_path)


# --- fonts, models ---

def test_font(tmp_path):
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "A"])
    fb.setupCharacterMap({65: "A"})
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0)); pen.lineTo((500, 700)); pen.lineTo((900, 0)); pen.closePath()
    fb.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": pen.glyph()})
    fb.setupHorizontalMetrics({".notdef": (500, 0), "A": (1000, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "T", "styleName": "R"})
    fb.setupOS2(); fb.setupPost()
    p = tmp_path / "f.ttf"
    fb.save(p)
    assert roundtrip(fonts, p, "ttf", tmp_path) == ["woff2", "woff"]
    assert fonts.targets(tmp_path / "o_woff2/out.woff2", "woff2")[0].id == "ttf"


def test_stl(tmp_path):
    m = trimesh.creation.icosphere(subdivisions=2, radius=0.001234567)
    m.apply_translation([1 / 3, 1e4 / 7, -2e-5 / 3])
    p = tmp_path / "m.stl"
    m.export(p)
    assert len(roundtrip(models, p, "stl", tmp_path)) == 5


# --- detection ---

def test_wrong_extension(tmp_path):
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", "x")
    assert detect(p, "holiday.jpg") == "docx"
    assert detect(write(tmp_path, "b", b"\x89PNG\r\n\x1a\n...."), "x.txt") == "png"
    assert detect(write(tmp_path, "c", "BMW is a car"), "x.txt") == "txt"
    assert detect(write(tmp_path, "d", ""), "x.txt") is None
    assert detect(write(tmp_path, "e", b"\x00\x01\x02\x03\x04junk"), "x.qqq") is None
