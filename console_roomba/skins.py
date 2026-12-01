"""Roomba glyph layouts, one grid of characters per footprint size.

Each grid has one string per footprint row, one character per cell, and the characters
may all differ. Sizes without an entry are drawn filled with FALLBACK, so changing
ROOMBA_W/ROOMBA_H in game.py never breaks rendering.
"""

import locale

FALLBACK = "@"

# Used when the terminal locale is UTF-8. To try another 2x2 look, comment out the active
# (2, 2) entry and uncomment exactly one alternative (each dict key may appear only once).
SHAPES_UNICODE = {
    (1, 1): ["@"],
    # B: rounded box (active) ~ TOO SKINNY
    # (2, 2): ["╭╮",
    #          "╰╯"],
    # A: diamond (ASCII) ~ OK
    # (2, 2): ["/\\",
    #          "\\/"],
    # C: quadrant ring ~ BEST
    (2, 2): ["▛▜",
             "▙▟"],
    # D: diamond blocks ~ BAD
    # (2, 2): ["◢◣",
    #          "◥◤"],
    # E: corner brackets ~ TOO HOLLOW
    # (2, 2): ["⌜⌝",
    #          "⌞⌟"],
    # F: dome + wheels ~ WRONG PERSPECTIVE
    # (2, 2): ["▗▖",
    #          "◖◗"],
    # G: ASCII pill ~ IDK WHAT THIS IS EVEN SUPPOSED TO LOOK LIKE
    # (2, 2): ["(\"",
    #          ")'"],
    # H: bumper (double line) ~ FINE BUT SKINNY
    # (2, 2): ["╔╗",
    #          "╚╝"],
    # I: eye / lens ~ FINE
    # (2, 2): ["◜◝",
    #          "◟◞"],
    (4, 2): ["╭──╮",
             "╰──╯"],
}

# Pure-ASCII versions for terminals that can't show Unicode.
SHAPES_ASCII = {
    (1, 1): ["@"],
    (2, 2): ["/\\",
             "\\/"],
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
