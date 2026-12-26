"""Time-sampled Bob camera and event rail, with a common technical drawing surface."""

from .cues import MID
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont, ImageFilter

NAVY = "#071421"
TEXT = "#f0f7ff"
MUTED = "#a8bed3"
AQUA = "#61efd7"
GOLD = "#ffca67"


@lru_cache(None)
def face(size, mono):
    if mono:
        return ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", size)
    return ImageFont.truetype(
        "/System/Library/Fonts/Hiragino Sans GB.ttc", size, index=2
    )


@lru_cache(None)
def surface():
    bg = Image.new("RGB", (1600, 900), NAVY)
    glow = ImageDraw.Draw(bg)
    glow.ellipse((190, 132, 1410, 479), "#16486a")
    bg = bg.filter(ImageFilter.GaussianBlur(109))
    pen = ImageDraw.Draw(bg, "RGBA")
    for x in range(-960, 2600, 95):
        pen.line((800 + (x - 800) * 0.39, 160, x, 469), (130, 202, 246, 25))
    for j in range(14):
        y = round(160 + 309 * (j / 13) ** 1.65)
        pen.line((0, y, 1600, y), (130, 202, 246, 24))
    return bg


@lru_cache(6)
def pose(name, index, w):
    return (
        Image.open(f"build/{name}_{index:04}.png")
        .convert("RGBA")
        .resize((w, round(0.3 * w)), Image.Resampling.LANCZOS)
    )


class Reader:
    def __init__(self, p):
        self.image = surface().copy()
        self.d = ImageDraw.Draw(self.image)
        self.p = p

    def text(self, x, y, s, size=36, color=TEXT, align="mm", mono=False):
        self.d.text((x, y), s, font=face(size, mono), fill=color, anchor=align)

    def rail(self, w=1320, y=302, partial=None):
        q = round(self.p * 120)
        if partial is not None:
            layer = pose("partial", partial, w)
        elif q % 2 and q // 2 in MID:
            layer = pose("mid", MID[q // 2], w)
        else:
            layer = pose("reader", min(779, round(self.p * 60)), w)
        self.image.paste(layer, (800 - w // 2, y - layer.height // 2), layer)

    def rule(self, x1, x2, y, col="#284156", width=2):
        self.d.line((x1, y, x2, y), col, width)

    def footer(self, caption, progress):
        self.rule(68, 1532, 766)
        self.text(800, 826, caption, 40)
        self.rule(0, 1600, 896, "#24435a", 8)
        self.rule(0, round(progress * 1600), 896, AQUA, 8)
