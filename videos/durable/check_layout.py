"""Sample text layout after Bob rendering and before final encoding."""

import film
from PIL import ImageDraw

orig = ImageDraw.ImageDraw.text


def audit(self, xy, text, **kw):
    opts = {k: v for k, v in kw.items() if k in ("anchor", "font", "stroke_width")}
    x, y, w, h = self.textbbox(xy, text, **opts)
    if x < 0 or w > 1600 or y < 0 or h > 900:
        raise RuntimeError(f"{i}: {text} at {x,y,w,h}")
    for a, b, c, d, s in rects:
        if min(c, w) > max(a, x) and min(d, h) > max(b, y):
            raise AssertionError(f"overlap at cue {i}: {text} and {s}")
    rects.append((x, y, w, h, text))
    return orig(self, xy, text, **kw)


def check():
    global i, rects
    for i in range(len(film.lines)):
        for fraction in [0, 0.22, 0.48, 0.75, 0.99]:
            f = round(
                film.starts[i] + fraction * (film.starts[i + 1] - film.starts[i] - 1)
            )
            rects = []
            im = film.render(f)
            assert im.size == (1600, 900)
            if i == 56 and fraction == 0.99:
                assert any("等待确认" in q[-1] for q in rects)
    print(f"{5*len(film.lines)} frames checked")


if __name__ == "__main__":
    from unittest.mock import patch

    with patch.object(ImageDraw.ImageDraw, "text", audit):
        check()
