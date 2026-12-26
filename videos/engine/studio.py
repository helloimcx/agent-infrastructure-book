"""Shared teaching stage: Bob object layers, data flow, labels and code."""

from functools import lru_cache
from math import sin, cos
from PIL import Image, ImageDraw, ImageFilter
from .reader import Reader, face, AQUA, TEXT, MUTED, NAVY

CORAL = "#ff9577"
BLUE = "#8ac9ff"
RULE = "#35536c"


def ease(v):
    v = max(0, min(1, v))
    return v * v * (3 - 2 * v)


def span(u, a, b):
    return ease((u - a) / (b - a))


@lru_cache(36)
def image(name):
    src = Image.open("build/" + name + ".png").convert("RGBA")
    if name.startswith(("stage", "lease", "open", "dispatch", "reader")):
        return src
    return src.crop(src.getbbox())


@lru_cache(70)
def sized(name, h):
    src = image(name)
    return src.resize((round(h * src.width / src.height), h), Image.Resampling.LANCZOS)


@lru_cache(24)
def pool(width):
    layer = Image.new("RGBA", (2 * width, width // 2))
    ImageDraw.Draw(layer).ellipse(
        (width * 0.5, width * 0.18, width * 1.5, width * 0.32), (1, 7, 17, 205)
    )
    return layer.filter(ImageFilter.GaussianBlur(0.046 * width))


class Studio(Reader):
    def __init__(self, u, t):
        super().__init__(u)
        self.u = u
        self.t = t

    def header(self, title, topic):
        self.text(71, 60, title, 51, TEXT, "lm")
        self.text(1529, 55, topic, 27, AQUA, "rm", True)
        self.rule(68, 1532, 114)

    def label(self, x, y, words, c=AQUA, size=32):
        w = self.d.textlength(words, font=face(size, False)) / 2 + 23
        self.d.rounded_rectangle((x - w, y - 33, x + w, y + 33), 14, NAVY, c, 2)
        self.text(x, y - 1, words, size, c)

    def note(self, words, c=AQUA):
        self.text(800, 700, words, 36, c)

    def obj(self, name, x, y, h, shadow=False):
        if h < 2:
            return
        pic = sized(name, round(h))
        if shadow:
            shade = pool(round(h * 0.77))
            self.image.paste(
                shade,
                (round(x - shade.width / 2), round(y + h * 0.48 - shade.height / 2)),
                shade,
            )
        self.image.paste(
            pic, (round(x - pic.width / 2), round(y - pic.height / 2)), pic
        )

    def worker(self, x, y, h, off=False):
        turn = round(15 + 14 * cos(self.t * 0.96))
        obj = "sleep" if off or self.t % 4 < 0.12 else f"turn_{turn:04}"
        self.obj(obj, x, y + 4 * sin(self.t * 3), h, True)

    def flow(self, x, y, z, label, u, c=AQUA):
        # Keep text readable even while the packet moves.
        delta = z - x
        tip = x + delta * u
        self.rule(x, z, y, RULE, 4)
        self.rule(x, tip, y, c, 5)
        for pos in [x, z]:
            self.d.ellipse(
                (pos - 6, y - 6, pos + 6, y + 6),
                fill=c if pos == x or u == 1 else MUTED,
            )
        self.label(tip, y, label, c)

    def fields(self, x, y, w, values, active, spacing=112, c=AQUA):
        for index, (key, value) in enumerate(values):
            cy = y + index * spacing
            self.rule(x, x + w, cy + spacing * 0.43, RULE)
            if active == index:
                self.rule(x, x + w * span(self.u, 0, 0.6), cy + spacing * 0.43, c, 3)
            self.text(x, cy, key, 32, c if active == index else MUTED, "lm")
            self.text(x + w, cy, value, 35, c if active == index else TEXT, "rm")

    def code(self, x, y, lines, active, width, size=32, spacing=58, color=AQUA):
        for j, line in enumerate(lines):
            cy = y + spacing * j
            if j == active:
                self.d.rectangle((x - 16, cy - 24, x + width, cy + 24), "#153548")
                self.d.rectangle((x - 16, cy - 24, x - 10, cy + 24), color)
            self.text(x + 6, cy, line, size, color if active == j else TEXT, "lm", True)
