"""Roomba glyph layouts per footprint size.

Sizes without an entry are drawn filled with FALLBACK, so changing a roomba type's
size in game.py never breaks rendering.
"""

import locale

FALLBACK = "@"

# For terminals with a UTF-8 locale.
SHAPES_UNICODE = {
    (1, 1): ["@"],
    (2, 2): ["▛▜",
             "▙▟"],
    (3, 3): ["▛▀▜",
             "▌+▐",
             "▙▄▟"],
    (4, 2): ["╭──╮",
             "╰──╯"],
}

# Pure-ASCII fallback for terminals that can't show Unicode.
SHAPES_ASCII = {
    (1, 1): ["@"],
    (2, 2): ["/\\",
             "\\/"],
    (3, 3): ["/-\\",
             "|+|",
             "\\-/"],
    (4, 2): ["/--\\",
             "\\--/"],
}


def unicode_supported():
    return locale.getpreferredencoding(False).lower().replace("-", "") == "utf8"


def glyph_cells(width, height, unicode_ok=None):
    """Characters for a width x height roomba, flattened row-major (same order as the footprint)."""
    if unicode_ok is None:
        unicode_ok = unicode_supported()
    shapes = SHAPES_UNICODE if unicode_ok else SHAPES_ASCII
    grid = shapes.get((width, height))
    if grid and len(grid) == height and all(len(row) == width for row in grid):
        return [ch for row in grid for ch in row]
    return [FALLBACK] * (width * height)
