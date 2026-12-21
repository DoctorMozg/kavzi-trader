# ruff: noqa: INP001
"""Draws the KavziTrader logo SVGs: a framed K whose upper arm is a gold arrow."""

import logging
import math
import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

logger = logging.getLogger(__name__)

INK, PAPER, GOLD = "#0e0f12", "#f3f4f2", "#cba344"
THICKNESS = 8
BAND = THICKNESS * math.sqrt(2)  # vertical span of a 45° band of that thickness
TIP, HEAD = (50.0, 14.0), 17.0  # arrowhead: right triangle in the top-right corner
GAP = 3.0  # between the arm and the lower leg
BOTTOM = 50.0
WORDMARK_X = 84.0

Point = tuple[float, float]


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def points(ps: list[Point]) -> str:
    return " ".join(f"{fmt(x)},{fmt(y)}" for x, y in ps)


def k_shapes() -> dict[str, list[Point]]:
    """Polygons of the K on the 64 grid; the arm axis hits the arrowhead's centre."""
    base = TIP[0] - HEAD - TIP[1]  # hypotenuse: x - y = base
    axis = TIP[0] + TIP[1]  # arm axis: y = axis - x
    lo, up = axis + BAND / 2, axis - BAND / 2
    cut = lo + GAP
    return {
        "stem": [(14, 14), (22, 14), (22, BOTTOM), (14, BOTTOM)],
        "arm": [
            (22, up - 22),
            (22, lo - 22),
            ((lo + base) / 2, (lo - base) / 2),
            ((up + base) / 2, (up - base) / 2),
        ],
        "leg": [
            ((cut - BAND) / 2, (cut + BAND) / 2),
            (cut / 2, cut / 2),
            (BOTTOM, BOTTOM),
            (BOTTOM - BAND, BOTTOM),
        ],
        "head": [(TIP[0] - HEAD, TIP[1]), TIP, (TIP[0], TIP[1] + HEAD)],
    }


def mark_body(ink: str, *, framed: bool) -> str:
    k = k_shapes()
    frame = (
        f'<path fill="{ink}" fill-rule="evenodd" d="M0 0H64V64H0ZM6 6V58H58V6Z"/>'
        if framed
        else ""
    )
    return (
        f'{frame}<g fill="{ink}"><polygon points="{points(k["stem"])}"/>'
        f'<polygon points="{points(k["arm"])}"/>'
        f'<polygon points="{points(k["leg"])}"/></g>'
        f'<polygon fill="{GOLD}" points="{points(k["head"])}"/>'
    )


def wrap(body: str, width: float, scale: int) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {fmt(width)} 64" '
        f'width="{fmt(width * scale)}" height="{64 * scale}" role="img" '
        f'aria-labelledby="t"><title id="t">KavziTrader</title>{body}</svg>\n'
    )


def wordmark(font_path: Path) -> tuple[str, float]:
    """Outlines "KavziTrader" in Archivo 800 with its cap height matching the K stem."""
    font = instantiateVariableFont(TTFont(font_path), {"wght": 800, "wdth": 100})
    glyphs, cmap, hmtx = font.getGlyphSet(), font.getBestCmap(), font["hmtx"]
    scale = (BOTTOM - 14) / font["OS/2"].sCapHeight
    track = -0.03 * font["head"].unitsPerEm
    pen = SVGPathPen(glyphs, fmt)
    advance = 0.0
    for ch in "KavziTrader":
        name = cmap[ord(ch)]
        origin = WORDMARK_X + advance * scale
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, origin, BOTTOM)))
        advance += hmtx[name][0] + track
    width = round(WORDMARK_X + (advance - track) * scale + 6)
    return pen.getCommands(), width


def build(out: Path, font_path: Path) -> None:
    (out / "kavzitrader-mark-paper.svg").write_text(
        wrap(mark_body(INK, framed=True), 64, 1)
    )
    (out / "kavzitrader-mark-enamel.svg").write_text(
        wrap(mark_body(PAPER, framed=True), 64, 1)
    )
    # Favicon: a filled enamel tile reads on light and dark tabs; its edge is the frame.
    tile = f'<rect width="64" height="64" rx="3" fill="{INK}"/>'
    (out / "kavzitrader-icon.svg").write_text(
        wrap(tile + mark_body(PAPER, framed=False), 64, 1)
    )
    text, width = wordmark(font_path)
    for name, ink in (("paper", INK), ("enamel", PAPER)):
        body = mark_body(ink, framed=True) + f'<path fill="{ink}" d="{text}"/>'
        (out / f"kavzitrader-logo-{name}.svg").write_text(wrap(body, width, 2))
    logger.info("Wrote logo SVGs to %s", out)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("fontTools").setLevel(logging.WARNING)
    match sys.argv[1:]:
        case [out, font]:
            build(Path(out), Path(font))
        case _:
            sys.exit("usage: build_logo.py OUT_DIR ARCHIVO_FONT")
