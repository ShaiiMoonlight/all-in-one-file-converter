import io
import threading
import time

import pymupdf
import pytest
from PIL import Image
from starlette.testclient import TestClient

from converter.app import create_app
from converter.core import Cancelled, ConversionError, cancel_event
from converter.downloads import Downloads
from converter.engines import pdf
from converter.jobs import Desk, Store
from converter.pdf import Pdf
from converter.prefs import History, Settings


def make(path, pages, photos=False, form=False, **save):
    """Every page says which one it is, and links to the next."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=300, height=400 + i)
        page.insert_text((40, 60), f"{path.stem} page {i + 1}", fontsize=18)
        if photos:
            im, b = Image.effect_noise((900, 900), 60).convert("RGB"), io.BytesIO()
            im.save(b, "JPEG", quality=92)
            page.insert_image(pymupdf.Rect(40, 100, 260, 320), stream=b.getvalue())
        if form:
            w = pymupdf.Widget()
            w.field_name, w.field_value, w.field_type = f"{path.stem}{i}", f"typed {i}", pymupdf.PDF_WIDGET_TYPE_TEXT
            w.rect = pymupdf.Rect(40, 340, 200, 360)
            page.add_widget(w)
    for i in range(pages - 1):
        doc[i].insert_link({"kind": pymupdf.LINK_GOTO, "page": i + 1, "from": pymupdf.Rect(0, 0, 30, 30), "to": pymupdf.Point(0, 0)})
    doc.set_toc([[1, f"{path.stem} chapter {i + 1}", i + 1] for i in range(pages)])
    doc.set_metadata({"title": f"About {path.stem}"})
    doc.save(path, **save)
    return path


def put(parts, tmp_path, pictures="exact"):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    names = {str(p): p.stem for part in parts for p, _, _ in part}
    return pdf.save(parts, names, pictures, out)


def says(path):
    with pymupdf.open(path) as doc:
        return [p.get_text().split("\n")[0] for p in doc]


def everything(path):
    """All there is in a file, unpacked."""
    with pymupdf.open(path) as doc:
        return b"".join(doc.xref_object(x).encode() + (doc.xref_stream(x) or b"") for x in range(1, doc.xref_length()))


def test_reorder_turn_and_remove(tmp_path):
    a = make(tmp_path / "a.pdf", 5, photos=True, form=True)
    [out], result = put([[(a, 3, 1), (a, 0, 0), (a, 1, 3)]], tmp_path)
    assert result == "lossless" and says(out) == ["a page 4", "a page 1", "a page 2"]
    with pymupdf.open(out) as doc:
        assert [p.rotation for p in doc] == [90, 0, 270]
        assert doc.metadata["title"] == "About a"
        assert sorted(t[1:] for t in doc.get_toc()) == [["a chapter 1", 2], ["a chapter 2", 3], ["a chapter 4", 1]]
        assert [link["page"] for link in doc[1].get_links()] == [2]   # still leads to what was page 2
        assert [w.field_value for p in doc for w in p.widgets()] == ["typed 3", "typed 0", "typed 1"]
    left = everything(out)   # a page that was taken out is really gone
    assert b"chapter 1" in left and b"chapter 3" not in left and b"typed 2" not in left and b"a page 3" not in left


def test_join_in_any_order(tmp_path):
    a, b = make(tmp_path / "a.pdf", 3, form=True), make(tmp_path / "b.pdf", 2, form=True)
    [out], result = put([[(b, 1, 0), (a, 0, 0), (a, 1, 0), (b, 0, 2), (a, 2, 0)]], tmp_path)
    assert result == "lossless" and says(out) == ["b page 2", "a page 1", "a page 2", "b page 1", "a page 3"]
    with pymupdf.open(out) as doc:
        assert [1, "b", 1] in doc.get_toc() and [2, "a chapter 2", 3] in doc.get_toc() and [2, "b chapter 1", 4] in doc.get_toc()
        assert doc[1].get_links()[0]["page"] == 2 and doc[2].get_links()[0]["page"] == 4 and doc[3].get_links()[0]["page"] == 0
        assert len([w for p in doc for w in p.widgets()]) == 5


def test_joined_forms_and_what_was_removed(tmp_path):
    (tmp_path / "x").mkdir(), (tmp_path / "y").mkdir()
    a, b = make(tmp_path / "x/same.pdf", 3, form=True), make(tmp_path / "y/same.pdf", 3, form=True)   # the same field names twice
    with pymupdf.open(b) as doc:
        for page in doc:
            for w in page.widgets():
                w.field_value = f"other {page.number}"
                w.update()
        doc.saveIncr()
    [out], result = put([[(b, 2, 0), (a, 2, 0), (a, 0, 0), (b, 0, 0)]], tmp_path)
    with pymupdf.open(out) as doc:
        assert [w.field_value for p in doc for w in p.widgets()] == ["other 2", "typed 2", "typed 0", "other 0"]
        names = [w.field_name for p in doc for w in p.widgets()]
        assert len(set(names)) == 4   # or typing in one would change the other
    assert result == "lossless"
    left = everything(out)
    assert b"same chapter 1" in left and not any(gone in left for gone in (b"same chapter 2", b"typed 1", b"other 1", b"same page 2"))


def test_how_colours_blend_survives_joining(tmp_path):
    a, b = make(tmp_path / "a.pdf", 2), make(tmp_path / "b.pdf", 1)
    with pymupdf.open(a) as doc:
        space = doc.get_new_xref()
        doc.update_object(space, "[/CalRGB <</WhitePoint [0.95 1 1.09] /Gamma [1.8 1.8 1.8]>>]")
        doc.xref_set_key(doc[1].xref, "Group", f"<</Type/Group/S/Transparency/CS {space} 0 R>>")
        doc.saveIncr()
    [out], result = put([[(b, 0, 0), (a, 1, 0)]], tmp_path)
    with pymupdf.open(out) as doc:
        kind, group = doc.xref_get_key(doc[1].xref, "Group")
        assert "Transparency" in (group if kind == "dict" else doc.xref_object(int(group.split()[0])))
        assert b"/CalRGB" in everything(out) and doc.xref_get_key(doc[0].xref, "Group")[0] == "null"
    assert result == "lossless"


def test_a_page_as_big_as_a_wall(tmp_path):
    with pymupdf.open() as doc:
        doc.new_page(width=14000, height=14000).insert_text((500, 900), "a big page", fontsize=400)
        doc[0].set_cropbox(doc[0].rect)
        doc.xref_set_key(doc[0].xref, "UserUnit", "3")
        doc.save(tmp_path / "a.pdf")
    assert put([[(tmp_path / "a.pdf", 0, 1)]], tmp_path)[1] == "lossless"


def test_split(tmp_path):
    a = make(tmp_path / "a.pdf", 4)
    outs, result = put([[(a, 0, 0)], [(a, 1, 0), (a, 2, 0)], [(a, 3, 0)]], tmp_path)
    assert result == "lossless" and [says(o) for o in outs] == [["a page 1"], ["a page 2", "a page 3"], ["a page 4"]]
    assert b"a page 4" not in everything(outs[0])


def test_shrinking(tmp_path):
    a = make(tmp_path / "a.pdf", 3, photos=True)
    part = [[(a, n, 0) for n in range(3)]]
    exact, smaller, smallest = (put(part, tmp_path / k if (tmp_path / k).mkdir() is None else None, k) for k in pdf.PICTURES)
    assert (exact[1], smaller[1], smallest[1]) == ("lossless", "lossy", "lossy")
    sizes = [r[0][0].stat().st_size for r in (exact, smaller, smallest)]
    assert sizes[0] > sizes[1] * 1.4 and sizes[1] > sizes[2] * 1.4
    assert says(smallest[0][0]) == says(a)
    # With no pictures there is nothing to lose, so nothing is.
    plain = make(tmp_path / "plain.pdf", 3)
    (tmp_path / "p").mkdir()
    assert put([[(plain, n, 0) for n in range(3)]], tmp_path / "p", "smallest")[1] == "lossless"


def test_the_check_notices(tmp_path, monkeypatch):
    a, b = make(tmp_path / "a.pdf", 2, photos=True), make(tmp_path / "b.pdf", 2, photos=True)
    right = [[str(a), 0, 0], [str(a), 1, 0]]
    assert pdf._same(right, a, lambda n: None)
    assert not pdf._same(right, b, lambda n: None)
    assert not pdf._same(right[::-1], a, lambda n: None) and not pdf._same(right[:1], a, lambda n: None)
    assert not pdf._same([[str(a), 0, 1], right[1]], a, lambda n: None)


def test_what_cannot_be_opened(tmp_path):
    locked = make(tmp_path / "a.pdf", 1, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(ConversionError, match="password"):
        pdf.look(locked, "pdf")
    (tmp_path / "b.pdf").write_bytes(b"%PDF-1.4\nnothing here")
    with pytest.raises(ConversionError):
        pdf.look(tmp_path / "b.pdf", "pdf")
    with pytest.raises(ConversionError, match="Only PDFs"):
        pdf.look(tmp_path / "c.txt", "txt")


def test_pictures_of_pages(tmp_path):
    a = make(tmp_path / "a.pdf", 2)
    assert pdf.look(a, "pdf") == pdf.Facts(2, False)
    im = Image.open(io.BytesIO(pdf.picture(a, 1, 360)))
    assert im.format == "JPEG" and max(im.size) in (360, 361)


def test_can_be_stopped(tmp_path):
    a = make(tmp_path / "a.pdf", 300)
    stop = threading.Event()
    threading.Timer(0.6, stop.set).start()
    token, began = cancel_event.set(stop), time.time()
    try:
        with pytest.raises(Cancelled):
            put([[(a, n, 0) for n in range(300)]] * 20, tmp_path)
    finally:
        cancel_event.reset(token)
    assert time.time() - began < 5


def test_through_the_app(tmp_path):
    settings = Settings(tmp_path)
    history = History(tmp_path, settings)
    page, downloads = Pdf(tmp_path / "pdf", 1, settings, history), Downloads(tmp_path, settings, history)
    desk = Desk(convert=Store(tmp_path / "work"), pdf=page)
    a, b, note = make(tmp_path / "Été.pdf", 3, photos=True), make(tmp_path / "b.pdf", 2), tmp_path / "a.txt"
    note.write_text("hi")
    before = a.read_bytes()
    api = TestClient(create_app(desk.stores["convert"], downloads, "k", desk=desk, pick=lambda folder: [a, b, note]), headers={"X-Key": "k"})
    post = lambda name, **body: api.post(f"/api/{name}", json=body)

    def settled():
        end = time.time() + 30
        while time.time() < end and (page.busy() or not all(f.ready for f in page.files.values())):
            time.sleep(0.05)
        return api.get("/api/state").json()["pdf"]
    try:
        post("page", page="pdf")
        post("pick")
        seen = {f["name"]: f for f in settled()["files"]}
        assert [f["pages"] for f in seen.values()] == [3, 2, 0] and "Only PDFs" in seen["a.txt"]["error"]
        x, y = seen["Été.pdf"]["id"], seen["b.pdf"]["id"]
        assert api.get(f"/paper/k/{x}/2/300").headers["content-type"] == "image/jpeg"
        assert api.get(f"/paper/no/{x}/0/300").status_code == 403 and api.get(f"/paper/k/{x}/9/300").status_code == 404
        for wrong in ([], [[]], [[[x, 3, 0]]], [[[x, -1, 0]]], [[[x, 0, 0], [x, 0, 1]]], [[["nope", 0, 0]]]):
            assert post("pdf-save", parts=wrong, pictures="exact").status_code == 400
        assert post("pdf-save", parts=[[[x, 0, 0]]], pictures="tiny").status_code == 400

        def save(parts, pictures="exact"):
            assert post("pdf-save", parts=parts, pictures=pictures).status_code == 200
            return settled()["job"]
        job = save([[[y, 0, 0], [x, 0, -1], [y, 1, 0]]])
        assert (job["status"], job["result"], job["name"], job["count"]) == ("done", "lossless", "b (joined).pdf", 1)
        with pymupdf.open(tmp_path / "Converted/b (joined).pdf") as doc:
            assert doc[1].rotation == 270
        assert save([[[x, 0, 0]], [[x, 1, 0], [x, 2, 0]]])["name"] == "Été (split)"
        assert sorted(p.name for p in (tmp_path / "Converted/Été (split)").iterdir()) == ["Été-1.pdf", "Été-2.pdf"]
        assert save([[[x, 2, 0]]])["name"] == "Été (edited).pdf"
        job = save([[[x, n, 0] for n in range(3)]], "smallest")
        assert job["name"] == "Été (smaller).pdf" and job["result"] == "lossy" and job["size"] < job["before"] / 2
        assert "b.pdf and 1 more" in {i["source"] for i in history.view()}
        assert {i["what"] for i in history.view()} == {"joined", "split", "edited", "shrunk"} and a.read_bytes() == before
        post("remove", page="pdf", ids=[x])
        assert [f["name"] for f in settled()["files"]] == ["b.pdf", "a.txt"]
    finally:
        downloads.close()
        desk.close()
