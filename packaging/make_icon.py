"""Draws the program's icon: an equals sign on blue."""
import sys

from PIL import Image, ImageDraw

big = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
d = ImageDraw.Draw(big)
d.rounded_rectangle((0, 0, 1023, 1023), 220, "#2438c9")
for top in (330, 570):
    d.rectangle((232, top, 791, top + 130), "white")
big.save(sys.argv[1], sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
