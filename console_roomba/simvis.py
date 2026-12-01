"""Live curses preview for headless simulations (`console_roomba --sim N --vis`).

Reuses the game's own room renderer. It only reads game state (never the RNG), so a watched
run produces exactly the same results as an unwatched one.
"""

import curses
import time

from . import sim
from .ui import App

QUIT_KEYS = (ord("q"), ord("Q"), 27)
DEFAULT_FPS = 25


def _clock(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


class SimApp(App):
    """The normal Room screen with a progress row and an abort hint instead of the shop hints."""

    def __init__(self, stdscr, game, label, duration):
        super().__init__(stdscr, game, save_path=None)
        self.label, self.duration = label, duration
        self.fraction = 0.0

    def show_message(self, y):
        h, w = self.stdscr.getmaxyx()
        pct = int(self.fraction * 100)
        text = f" {self.label}  {pct:3d}%  game {_clock(self.game.play_time)} / {_clock(self.duration)} "
        bar_w = w - len(text) - 3
        if bar_w < 8:
            self.put(y, 0, text, self.attr("accent", curses.A_BOLD))
            return
        self.put(y, 0, text, self.attr("accent", curses.A_BOLD))
        filled = int(self.fraction * bar_w)
        self.put(y, len(text), "[" + "#" * filled + "-" * (bar_w - filled) + "]")

    def hint_bar(self, text):
        super().hint_bar("Naive sim in progress   [Q] Abort")


class SimView:
    """`watch` callback for sim.run_sim*: redraws at ~fps and polls the keyboard."""

    def __init__(self, stdscr, label, duration, fps=DEFAULT_FPS, clock=time.monotonic):
        self.stdscr, self.label, self.duration = stdscr, label, duration
        self.interval = 1.0 / fps
        self.clock = clock
        self.app = None
        self.next_draw = 0.0
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.keypad(True)
        stdscr.nodelay(True)

    def _quit_requested(self):
        quit_ = False
        while True:
            key = self.stdscr.getch()
            if key == -1:
                return quit_
            quit_ = quit_ or key in QUIT_KEYS

    def __call__(self, game, fraction):
        now = self.clock()
        final = fraction >= 1.0
        if not final and now < self.next_draw:
            return True
        if self.app is None:
            self.app = SimApp(self.stdscr, game, self.label, self.duration)
        self.app.fraction = fraction
        self.app.draw()
        self.next_draw = now + self.interval
        return not self._quit_requested()
