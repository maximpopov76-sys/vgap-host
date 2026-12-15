"""XYPlan universe type 5 - Artificial.

The caption is drawn with planets on a 30 ly raster using a built-in 8-row
bitmap font; the rest of the map is free.  The text is centred on X and its
baseline sits 75 ly below the field centre.  The default caption "Planets"
reproduces the reference raster exactly (36 columns, 91 planets).
"""

from __future__ import annotations

from . import base

TYPE_NUMBER = 5
TYPE_NAME_EN = "Artificial"
TYPE_NAME_RU = "Искусственная"

PIXEL = 30  # ly between font pixels
BASELINE_DY = -75  # baseline row relative to the field centre
GLYPH_HEIGHT = 8
LETTER_GAP = 1  # empty columns between glyphs
MAX_TEXT_POINTS = base.N_PLANETS

# Reference raster of the default caption "Planets" (8 rows x 36 columns,
# 91 planets).  The font glyphs below are taken from it column by column.
TEXT = (
    "####..#.....................#.......",
    ".#..#.#.....................#.......",
    ".#..#.#.....................#.......",
    ".#..#.#...###..####...###..###..####",
    ".###..#..#..#..#...#.#...#..#..#....",
    ".#....#..#..#..#...#.#####..#..#####",
    ".#....#..#..#..#...#.#......#......#",
    "###...##..##.#.#...#..###...##.####.",
)

# 8-row bitmap font, "#" = planet, "." = empty.  'P', 'l', 'a', 'n', 'e', 't',
# 's' are the reference glyphs; the rest of the alphabet, digits and
# punctuation are drawn in the same 5x8 style.  Lowercase letters that have
# no glyph of their own are rendered as their uppercase form.
_GLYPHS: dict[str, tuple[str, ...]] = {
    # --- reference lowercase letters of "Planets" -------------------------
    "P": (
        "####.",
        ".#..#",
        ".#..#",
        ".#..#",
        ".###.",
        ".#...",
        ".#...",
        "###..",
    ),
    "l": (
        "#.",
        "#.",
        "#.",
        "#.",
        "#.",
        "#.",
        "#.",
        "##",
    ),
    "a": (
        ".....",
        ".....",
        ".....",
        ".###.",
        "#..#.",
        "#..#.",
        "#..#.",
        ".##.#",
    ),
    "n": (
        ".....",
        ".....",
        ".....",
        "####.",
        "#...#",
        "#...#",
        "#...#",
        "#...#",
    ),
    "e": (
        ".....",
        ".....",
        ".....",
        ".###.",
        "#...#",
        "#####",
        "#....",
        ".###.",
    ),
    "t": (
        ".#.",
        ".#.",
        ".#.",
        "###",
        ".#.",
        ".#.",
        ".#.",
        ".##",
    ),
    "s": (
        ".....",
        ".....",
        ".....",
        ".####",
        "#....",
        "#####",
        "....#",
        "####.",
    ),
    # --- uppercase A-Z ----------------------------------------------------
    "A": (".###.", "#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#....", "#.###", "#...#", "#...#", ".###."),
    "H": ("#...#", "#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": ("###", ".#.", ".#.", ".#.", ".#.", ".#.", ".#.", "###"),
    "J": ("...##", "....#", "....#", "....#", "....#", "#...#", "#...#", ".###."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "#...#", ".###."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#....", "#####"),
    # --- digits 0-9 -------------------------------------------------------
    "0": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "3": (".###.", "#...#", "....#", "..##.", "....#", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#.", "...#."),
    "5": ("#####", "#....", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": (".###.", "#...#", "#....", "####.", "#...#", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "....#", "#...#", ".###."),
    # --- punctuation ------------------------------------------------------
    " ": ("...", "...", "...", "...", "...", "...", "...", "..."),
    ".": (".", ".", ".", ".", ".", ".", "#", "#"),
}

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField("text", "Text", "Текст надписи", "text", "Planets"),
)


def _glyph(char: str) -> tuple[str, ...]:
    rows = _GLYPHS.get(char)
    if rows is None:
        rows = _GLYPHS.get(char.upper())
    if rows is None:
        raise ValueError(f"символ {char!r} не поддерживается шрифтом надписи")
    return rows


def raster(text: str) -> list[str]:
    """Bitmap rows of ``text`` (top row first), glyphs separated by one column."""
    lines = [""] * GLYPH_HEIGHT
    for index, char in enumerate(text):
        rows = _glyph(char)
        gap = "." * LETTER_GAP if index else ""
        for row in range(GLYPH_HEIGHT):
            lines[row] += gap + rows[row]
    return lines


def text_points(
    text: str = "Planets",
    pixel: int = PIXEL,
    baseline_dy: int = BASELINE_DY,
) -> list[base.IntPoint]:
    """Planet positions of the caption on the ``pixel`` raster (X-centred)."""
    lines = raster(text)
    count = sum(line.count("#") for line in lines)
    if count > MAX_TEXT_POINTS:
        raise ValueError(
            f"надпись {text!r}: {count} точек, допустимо не больше "
            f"{MAX_TEXT_POINTS}"
        )
    if count == 0:
        return []
    width = len(lines[0])
    x0 = base.CENTER[0] - (width - 1) * pixel // 2
    y0 = base.CENTER[1] + baseline_dy
    right = x0 + (width - 1) * pixel
    if x0 < base.COORD_MIN or right > base.COORD_MAX:
        raise ValueError(
            f"надпись {text!r} не помещается в поле: ширина {width} столбцов"
        )
    points: list[base.IntPoint] = []
    for row_index, line in enumerate(lines):
        for column, char in enumerate(line):
            if char == "#":
                points.append(
                    (x0 + column * pixel, y0 + (GLYPH_HEIGHT - 1 - row_index) * pixel)
                )
    return points


def generate(ctx: base.TypeContext) -> base.TypeMap:
    text = text_points(ctx.options.text("text", "Planets"))
    free = base.uniform_field(
        ctx.rng, base.N_PLANETS - len(text), exclude=text
    )
    points: list[base.Point] = [(float(x), float(y)) for x, y in text]
    points.extend((float(x), float(y)) for x, y in free)
    return base.TypeMap(points=points)
