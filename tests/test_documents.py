import subprocess
import zipfile

import openpyxl
import pymupdf
import pytest

from converter.core import ConversionError, have
from converter.detect import detect
from converter.engines import documents as d

MD = "# Title é\n\nHello **world**, a [link](http://x.y).\n\n- one\n- two\n"


@pytest.fixture(scope="session")
def docx(tmp_path_factory):
    t = tmp_path_factory.mktemp("doc")
    (t / "a.md").write_text(MD)
    return d.convert(t / "a.md", "md", "docx", t)[0]


@pytest.fixture(scope="session")
def pdf(tmp_path_factory):
    p = tmp_path_factory.mktemp("pdf") / "a.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Hello there")
        doc.save(p)
    return p


def go(p, fmt, target, tmp_path):
    offered = {t.id for t in d.targets(p, fmt)}
    if target not in offered and not (have("soffice") and have("ebook-convert")):
        pytest.skip("LibreOffice or Calibre isn't installed")
    assert target in offered
    outs = d.convert(p, fmt, target, tmp_path)
    assert outs and all(o.stat().st_size and detect(o, o.name) == target for o in outs)
    return outs


@pytest.mark.parametrize("t", ["docx", "html", "epub", "pdf", "txt", "rst", "tex", "odt", "rtf", "azw3"])
def test_markdown(tmp_path, t):
    p = tmp_path / "a.md"
    p.write_text(MD)
    go(p, "md", t, tmp_path)


@pytest.mark.parametrize("t", ["pdf", "odt", "rtf", "doc", "html", "txt", "md", "epub", "png"])
def test_word(docx, tmp_path, t):
    outs = go(docx, "docx", t, tmp_path)
    if t in ("txt", "md"):
        assert "Title é" in outs[0].read_text("utf-8")


@pytest.mark.parametrize("t", ["docx", "txt", "html", "png", "jpg", "tiff"])
def test_pdf(pdf, tmp_path, t):
    go(pdf, "pdf", t, tmp_path)


def test_locked_pdf(pdf, tmp_path):
    import pypdf
    w = pypdf.PdfWriter(clone_from=pdf)
    w.encrypt("secret")
    w.write(tmp_path / "l.pdf")
    with pytest.raises(ConversionError, match="password"):
        d.targets(tmp_path / "l.pdf", "pdf")


def test_every_sheet_reaches_csv(tmp_path):
    b = openpyxl.Workbook()
    b.active.append(["a", 1.5])
    b.create_sheet("Second").append(["é", "x,y"])
    p = tmp_path / "a.xlsx"
    b.save(p)
    out = tmp_path / "o"
    out.mkdir()
    outs = go(p, "xlsx", "csv", out)
    assert len(outs) == 2
    assert any('é,"x,y"' in o.read_text("utf-8") for o in outs)
    for t in ("ods", "pdf", "xls"):
        go(p, "xlsx", t, out)


def test_slides(docx, tmp_path):
    subprocess.run(["pandoc", "-f", "markdown", "-o", tmp_path / "a.pptx"], input=b"# One\n\nx\n\n# Two\n\ny\n", check=True)
    assert detect(tmp_path / "a.pptx", "a") == "pptx"
    assert len(go(tmp_path / "a.pptx", "pptx", "png", tmp_path)) == 2
    go(tmp_path / "a.pptx", "pptx", "odp", tmp_path)


def test_ebook(tmp_path):
    p = tmp_path / "a.md"
    p.write_text(MD)
    epub = d.convert(p, "md", "epub", tmp_path)[0]
    o = tmp_path / "o"
    o.mkdir()
    for t in ("mobi", "azw3", "pdf"):
        go(epub, "epub", t, o)


@pytest.mark.parametrize("fmt", ["docx", "odt", "rtf"])
def test_word_without_libreoffice(docx, tmp_path, monkeypatch, fmt):
    monkeypatch.setattr(d, "_office", lambda: False)
    src = docx if fmt == "docx" else go(docx, "docx", fmt, tmp_path)[0].rename(tmp_path / f"src.{fmt}")
    offered = [t.id for t in d.targets(src, fmt) if t.id != "azw3"]
    assert {"html", "md", "txt"} <= set(offered)
    for t in offered:
        (tmp_path / t).mkdir()
        go(src, fmt, t, tmp_path / t)


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_text(tmp_path, end):
    p = tmp_path / "a.txt"
    p.write_text("\n  héllo <b>&amp; \n\ttab\n\n", "utf-8", newline=end)
    assert [t.id for t in d.targets(p, "txt") if t.lossless] == ["html"]
    assert d.verify(p, "txt", "html", d.convert(p, "txt", "html", tmp_path))
    go(p, "txt", "pdf", tmp_path)


def test_word_pictures_survive_and_outside_ones_are_dropped(tmp_path):
    from PIL import Image
    Image.new("RGB", (30, 30), "red").save(tmp_path / "pic.png")
    (tmp_path / "a.md").write_text(f"x\n\n![in]({tmp_path}/pic.png)\n")
    subprocess.run(["pandoc", "-o", tmp_path / "a.docx", tmp_path / "a.md"], check=True)
    page = go(tmp_path / "a.docx", "docx", "md", tmp_path)[0].read_text()
    assert "data:image/png;base64," in page
    epub = go(tmp_path / "a.docx", "docx", "epub", tmp_path)[0]
    assert any(n.endswith(".png") for n in zipfile.ZipFile(epub).namelist())
    out = go(tmp_path / "a.md", "md", "docx", tmp_path)[0]
    assert not any("media" in n for n in zipfile.ZipFile(out).namelist())
