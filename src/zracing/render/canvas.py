"""Drawing primitives for the image cards.

A dark theme in the spirit of the other racing bots in the server: rounded
panels on a near-black card, small caps section labels, numbers that carry
colour only when the colour means something (green better, red worse, gold
for a podium).

Everything is drawn on a tall canvas with a `y` cursor that moves down as
blocks are added, then cropped to what was drawn. 1000 px wide: Discord
shrinks it to fit a phone, so sizes here are chosen to stay readable at
roughly 40% scale.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"

WIDTH = 1000
PAD = 36
GAP = 20

BG = "#1b1a20"
PANEL = "#26242d"
PANEL_EDGE = "#34313d"
GRID = "#3a3744"
TEXT = "#efedf4"
MUTED = "#a8a3b4"
LABEL = "#c9c3d6"
ACCENT = "#fc6719"  # Zwift orange
GOOD = "#5ad18f"
BAD = "#ef6b6b"
GOLD = "#f2c14e"
SILVER = "#c9d0da"
BRONZE = "#d4925a"
BLUE = "#6ea8fe"

STATUS_COLOURS = {
    "provisional": ("PROVISIONAL", "#5b5868", TEXT),
    "final": ("FINAL", "#2f7d52", TEXT),
    "flagged": ("FLAGGED", "#a8741f", TEXT),
    "dq": ("DQ", "#b33b3b", TEXT),
}


@lru_cache(maxsize=64)
def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    name = {"regular": "Inter-Regular.otf", "semibold": "Inter-SemiBold.otf",
            "bold": "Inter-Bold.otf"}[weight]
    return ImageFont.truetype(str(FONTS / name), size)


def podium_colour(place: int | None) -> str | None:
    return {1: GOLD, 2: SILVER, 3: BRONZE}.get(place or 0)


@dataclass
class Series:
    points: list[tuple[float, float]]
    colour: str
    label: str = ""
    dashed: bool = False
    dots: bool = True
    width: int = 4
    line: bool = True


@dataclass
class Canvas:
    width: int = WIDTH
    height: int = 3200
    y: int = PAD
    image: Image.Image = field(init=False)
    draw: ImageDraw.ImageDraw = field(init=False)

    def __post_init__(self) -> None:
        self.image = Image.new("RGB", (self.width, self.height), BG)
        self.draw = ImageDraw.Draw(self.image)

    # -- output -------------------------------------------------------------

    def png(self) -> bytes:
        bottom = min(self.height, self.y + PAD)
        out = io.BytesIO()
        self.image.crop((0, 0, self.width, bottom)).save(out, format="PNG", optimize=True)
        return out.getvalue()

    # -- text ---------------------------------------------------------------

    def text(self, x: float, y: float, value: str, size: int = 26, weight: str = "regular",
             fill: str = TEXT, anchor: str = "la", max_width: float | None = None) -> float:
        """Draw text; returns its width. `max_width` truncates with an ellipsis."""
        face = font(size, weight)
        if max_width is not None:
            value = fit(value, face, max_width)
        self.draw.text((x, y), value, font=face, fill=fill, anchor=anchor)
        return self.draw.textlength(value, font=face)

    def label(self, x: float, y: float, value: str, fill: str = LABEL, size: int = 21) -> None:
        """A section label: small, bold, letter-spaced capitals."""
        face = font(size, "bold")
        for char in value.upper():
            self.draw.text((x, y), char, font=face, fill=fill)
            x += self.draw.textlength(char, font=face) + 2.2

    def width_of(self, value: str, size: int = 26, weight: str = "regular") -> float:
        return self.draw.textlength(value, font=font(size, weight))

    # -- shapes -------------------------------------------------------------

    def panel(self, x: float, y: float, w: float, h: float, fill: str = PANEL) -> None:
        self.draw.rounded_rectangle((x, y, x + w, y + h), radius=18, fill=fill,
                                    outline=PANEL_EDGE, width=2)

    def pill(self, x: float, y: float, value: str, fill: str, fg: str = TEXT,
             size: int = 19, anchor_right: bool = False) -> float:
        face = font(size, "bold")
        w = self.draw.textlength(value, font=face) + 26
        h = size + 16
        if anchor_right:
            x -= w
        self.draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=fill)
        self.draw.text((x + w / 2, y + h / 2), value, font=face, fill=fg, anchor="mm")
        return w

    def dot(self, x: float, y: float, r: float, fill: str) -> None:
        self.draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    def bar(self, x: float, y: float, w: float, h: float, fraction: float, fill: str) -> None:
        self.draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=GRID)
        if fraction > 0:
            filled = max(h, w * min(1.0, fraction))
            self.draw.rounded_rectangle((x, y, x + filled, y + h), radius=h // 2, fill=fill)

    # -- blocks -------------------------------------------------------------

    def kv_panel(self, x: float, y: float, w: float, title: str,
                 rows: Sequence[tuple[str, str, str | None]]) -> float:
        """A titled panel of label/value rows. Returns its height."""
        row_h = 40
        h = 72 + row_h * max(1, len(rows)) + 14
        self.panel(x, y, w, h)
        self.label(x + 24, y + 24, title)
        split = x + 24 + w * 0.42
        for i, (key, value, colour) in enumerate(rows):
            ry = y + 70 + i * row_h
            self.text(x + 24, ry, key, 25, fill=MUTED)
            self.text(split, ry, value, 25, "semibold", fill=colour or TEXT,
                      max_width=x + w - 20 - split)
        return h

    def chart(self, x: float, y: float, w: float, h: float, title: str,
              series: Sequence[Series], *, x_ticks: Sequence[tuple[float, str]] = (),
              y_format=lambda v: f"{v:.0f}", log_x: bool = False, invert_y: bool = False,
              y_range: tuple[float, float] | None = None, legend: bool = True,
              baseline: float | None = None) -> float:
        """A titled line chart in a panel. Returns its height."""
        self.panel(x, y, w, h)
        self.label(x + 24, y + 24, title)
        if legend:
            lx = x + w - 24
            for s in reversed([s for s in series if s.label]):
                tw = self.width_of(s.label, 20, "semibold")
                self.text(lx, y + 25, s.label, 20, "semibold", fill=MUTED, anchor="ra")
                lx -= tw + 12
                self._legend_mark(lx - 22, y + 37, s)
                lx -= 40

        left, right = x + 92, x + w - 30
        top, bottom = y + 78, y + h - 54
        points = [p for s in series for p in s.points]
        if not points:
            self.text(x + w / 2, (top + bottom) / 2, "Not enough races yet", 24, fill=MUTED,
                      anchor="mm")
            return h

        def tx(v: float) -> float:
            return math.log(v) if log_x else v

        xs = [tx(p[0]) for p in points]
        x0, x1 = min(xs), max(xs)
        if x0 == x1:
            x0, x1 = x0 - 1, x1 + 1
        if y_range:
            y0, y1 = y_range
        else:
            ys = [p[1] for p in points]
            y0, y1 = min(ys), max(ys)
            span = (y1 - y0) or max(1.0, abs(y1) * 0.1)
            y0, y1 = y0 - span * 0.12, y1 + span * 0.12

        def px(v: float) -> float:
            return left + (tx(v) - x0) / (x1 - x0) * (right - left)

        def py(v: float) -> float:
            f = (v - y0) / (y1 - y0)
            return (top + f * (bottom - top)) if invert_y else (bottom - f * (bottom - top))

        for i in range(4):
            gy = top + i * (bottom - top) / 3
            self.draw.line((left, gy, right, gy), fill=GRID, width=1)
            value = y0 + (y1 - y0) * ((i / 3) if invert_y else (1 - i / 3))
            self.text(left - 14, gy, y_format(value), 19, fill=MUTED, anchor="rm")
        for value, text in x_ticks:
            self.text(px(value), bottom + 16, text, 19, fill=MUTED, anchor="ma")
        if baseline is not None and min(y0, y1) < baseline < max(y0, y1):
            _dashed(self.draw, left, py(baseline), right, py(baseline), MUTED, 2, 8, 6)

        for s in series:
            pts = [(px(a), py(b)) for a, b in s.points]
            if len(pts) > 1 and s.line:
                if s.dashed:
                    for (ax, ay), (bx, by) in zip(pts, pts[1:], strict=False):
                        _dashed(self.draw, ax, ay, bx, by, s.colour, s.width)
                else:
                    self.draw.line(pts, fill=s.colour, width=s.width, joint="curve")
            if s.dots:
                for px_, py_ in pts:
                    self.dot(px_, py_, s.width + 3, s.colour)
                    self.dot(px_, py_, s.width - 1, BG)
        return h

    def radar(self, cx: float, cy: float, r: float, labels: Sequence[str],
              shapes: Sequence[tuple[Sequence[float], str]], label_size: int = 20) -> None:
        """A spider chart: one axis per label, values 0..1, the first axis at the
        top, going clockwise. Each shape is (values, colour), drawn translucent."""
        n = len(labels)

        def point(i: int, f: float) -> tuple[float, float]:
            angle = -math.pi / 2 + 2 * math.pi * i / n
            return cx + r * f * math.cos(angle), cy + r * f * math.sin(angle)

        for ring in (0.25, 0.5, 0.75, 1.0):
            self.draw.polygon([point(i, ring) for i in range(n)], outline=GRID, width=1)
        for i, text in enumerate(labels):
            self.draw.line((cx, cy, *point(i, 1.0)), fill=GRID, width=1)
            lx, ly = point(i, 1.0 + 26 / r)
            self.text(lx, ly, text, label_size, "semibold", fill=MUTED, anchor="mm")
        for values, colour in shapes:
            pts = [point(i, max(0.02, min(1.0, v))) for i, v in enumerate(values)]
            layer = Image.new("RGBA", self.image.size, (0, 0, 0, 0))
            ImageDraw.Draw(layer).polygon(pts, fill=_rgba(colour, 95))
            self.image.paste(layer, (0, 0), layer)
            self.draw.line([*pts, pts[0]], fill=colour, width=3, joint="curve")

    def _legend_mark(self, x: float, y: float, s: Series) -> None:
        if s.dashed:
            _dashed(self.draw, x, y, x + 28, y, s.colour, s.width)
        else:
            self.draw.line((x, y, x + 28, y), fill=s.colour, width=s.width)


def _rgba(colour: str, alpha: int) -> tuple[int, int, int, int]:
    colour = colour.lstrip("#")
    return int(colour[0:2], 16), int(colour[2:4], 16), int(colour[4:6], 16), alpha


def fit(value: str, face: ImageFont.FreeTypeFont, max_width: float) -> str:
    """Truncate with an ellipsis so `value` fits in `max_width` pixels."""
    if face.getlength(value) <= max_width:
        return value
    while value and face.getlength(value + "…") > max_width:
        value = value[:-1]
    return value.rstrip(" -:·") + "…"


def _dashed(draw: ImageDraw.ImageDraw, ax: float, ay: float, bx: float, by: float,
            colour: str, width: int, dash: float = 12, gap: float = 9) -> None:
    length = math.hypot(bx - ax, by - ay)
    if not length:
        return
    dx, dy = (bx - ax) / length, (by - ay) / length
    pos = 0.0
    while pos < length:
        end = min(pos + dash, length)
        draw.line((ax + dx * pos, ay + dy * pos, ax + dx * end, ay + dy * end),
                  fill=colour, width=width)
        pos = end + gap
