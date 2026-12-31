"""Small files for the finished program to convert on the build machine."""
import math
import struct
import sys
import wave
import zipfile
from pathlib import Path

import docx
import img2pdf
import numpy as np
from PIL import Image

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(1)
pixels = rng.integers(0, 256, (120, 160, 3), np.uint8)
Image.fromarray(pixels).save(out / "Été à la plage.png")
Image.fromarray(pixels).save(out / "photo.jpg", quality=90)
(out / "deep.ppm").write_bytes(b"P6\n40 40\n65535\n" + rng.bytes(40 * 40 * 6))
frames = [Image.new("RGB", (64, 48), (i * 40, 90, 200)) for i in range(5)]
frames[0].save(out / "moving.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
with wave.open(str(out / "tone.wav"), "wb") as w:
    w.setparams((1, 2, 22050, 0, "NONE", ""))
    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i / 9))) for i in range(22050)))
with zipfile.ZipFile(out / "things.zip", "w") as z:
    z.writestr("dossier/été.txt", "bonjour " * 200)
(out / "table.csv").write_text("id,name\n007,Zoë\n", "utf-8")
(out / "notes.md").write_text("# Notes\n\nSome **bold** text, é.\n", "utf-8")
(out / "lines.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", "utf-8")
(out / "shape.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30">'
                               '<circle cx="15" cy="15" r="12" fill="teal"/></svg>', "utf-8")
letter = docx.Document()
letter.add_heading("Letter")
letter.add_paragraph("Bonjour, é.")
letter.save(out / "letter.docx")
(out / "page.pdf").write_bytes(img2pdf.convert((out / "photo.jpg").read_bytes()))
(out / "broken.png").write_bytes((out / "Été à la plage.png").read_bytes()[:400])
