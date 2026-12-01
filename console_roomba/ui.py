"""Curses front-end: Room, Shop, Settings and Help screens."""

import curses
import os
import time

from .game import (
    FLOOR, MAX_ROOM_LEVEL, MAX_ROOMBAS, OBSTACLE, POWER, POWER_STEP, ROOM, ROOMBA, SPEED,
    SPEED_STEP, UI_COLS, UI_ROWS, fmt_money, grime_level, room_size_for_terminal,
)
from .save import save_game
from .skins import glyph_cells

os.environ.setdefault("ESCDELAY", "25")

KEY_ESC = 27
BACK_KEYS = (KEY_ESC, curses.KEY_BACKSPACE, 127, 8)
ENTER_KEYS = (curses.KEY_ENTER, 10, 13)
GRIME_GLYPHS = " .:*#"

FPS_CHOICES = [5, 10, 15, 20, 30, 60]
AUTOSAVE_CHOICES = [10, 30, 60, 120, 300]
OFFLINE_CHOICES = [0, 5, 10, 15, 20]
SIM_SPEED_CHOICES = [1, 2, 5, 10, 25, 50, 100]

ROOM_HINT = "[S] Shop  [O] Options  [?] Help  [Q] Quit"
ROOM_HINT_DEBUG = "[S] Shop  [O] Options  [R] New room  [-/+] Level  [$] Cash  [?] Help  [Q] Quit"
DEBUG_CASH = 10_000

HELP_TEXT = [
    "HOW IT WORKS",
    "Grime builds up on the floor. Your roombas wander on their own, clean the",
    "grime they roll over, and you earn money for every bit cleaned. Every tile a",
    "roomba touches gets at least one shade cleaner, leaving a trail. Spend money",
    "in the Shop on more roombas and upgrades. Leave it running -- it also earns",
    "(at a reduced rate) while the game is closed.",
    "",
    "ROOMS",
    "The bar at the bottom shows how much grime is left in the room. Get it below",
    "the '|' marker to unlock the next room in the Shop (Rooms tab). The marker",
    "creeps up the longer you stay in a room. Each new room starts filthy and is",
    "harder to keep clean, but pays more.",
    "",
    "KEYS",
    "  S          Shop              O   Options",
    "  ?          Help (toggle)     Q   Quit (saves)",
    "  Shop:      Up/Down or W/S to select, Enter to buy,",
    "             Tab / [ ] / 1-3 to change tab, Esc to return",
    "  Options:   Up/Down to select, Left/Right or Enter to change, Esc to return",
    "",
    "MAP",
    "  ' ' clean   '.' light   ':' moderate   '*' heavy   '#' worst",
    "  roomba (a few characters wide)  '=' furniture",
    "",
    "DEBUG (--debug)",
    "  R          Generate a new room sized to this terminal (keeps money/upgrades)",
    "  - / +      Go down / up one room level (starts a fresh room)",
    "  $          Add $10,000",
]


def _char(key):
    return chr(key).lower() if 0 <= key < 256 else ""


class App:
    def __init__(self, stdscr, game, save_path, debug=False, notice=None, logger=None):
        self.stdscr = stdscr
        self.game = game
        self.save_path = save_path
        self.debug = debug
        self.logger = logger
        self.running = True
        self.screen = "room"
        self.help_return = "room"
        self.shop_tab = 0
        self.shop_sel = 0
        self.settings_sel = 0
        self.message = notice or ""
        self.message_until = time.monotonic() + 12 if notice else 0.0
        self.pairs = {}
        self._init_colors()

    # --- setup ---------------------------------------------------------------------
    def _init_colors(self):
        self.has_color = False
        try:
            if not curses.has_colors():
                return
            curses.start_color()
            try:
                curses.use_default_colors()
                bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            specs = {
                "grime1": curses.COLOR_WHITE, "grime2": curses.COLOR_YELLOW,
                "grime3": curses.COLOR_YELLOW, "grime4": curses.COLOR_RED,
                "roomba": curses.COLOR_CYAN, "wall": curses.COLOR_WHITE,
                "obstacle": curses.COLOR_BLUE, "money": curses.COLOR_GREEN,
                "accent": curses.COLOR_CYAN, "bad": curses.COLOR_RED,
            }
            for i, (name, fg) in enumerate(specs.items(), start=1):
                curses.init_pair(i, fg, bg)
                self.pairs[name] = curses.color_pair(i)
            self.has_color = True
        except curses.error:
            self.has_color = False

    @property
    def color_on(self):
        return self.has_color and self.game.settings.colors

    def attr(self, name, mono=0):
        """Colored attribute when colors are on, otherwise the monochrome fallback."""
        if self.color_on:
            extra = {"grime1": curses.A_DIM, "grime3": curses.A_BOLD, "grime4": curses.A_BOLD,
                     "roomba": curses.A_BOLD, "accent": curses.A_BOLD, "money": curses.A_BOLD}
            return self.pairs[name] | extra.get(name, 0)
        return mono

    # --- helpers -------------------------------------------------------------------
    def put(self, y, x, text, attr=0):
        h, w = self.stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        text = text[: max(0, w - x - (1 if y == h - 1 else 0))]
        try:
            self.stdscr.addstr(y, x, text, attr)
        except curses.error:
            pass

    def flash(self, text, seconds=4.0):
        self.message = text
        self.message_until = time.monotonic() + seconds

    def show_message(self, y):
        if self.message and time.monotonic() < self.message_until:
            self.put(y, 1, self.message, self.attr("accent", curses.A_BOLD))

    def save(self):
        try:
            save_game(self.game, self.save_path)
        except OSError as exc:
            self.flash(f"Save failed: {exc}")

    def hint_bar(self, text):
        h, w = self.stdscr.getmaxyx()
        self.put(h - 1, 0, text.ljust(w - 1), self.attr("accent", curses.A_REVERSE) | curses.A_REVERSE)

    # --- input ---------------------------------------------------------------------
    def handle_key(self, key):
        if key == -1 or key == curses.KEY_RESIZE:
            return
        if key == ord("?"):
            if self.screen == "help":
                self.screen = self.help_return
            else:
                self.help_return = self.screen
                self.screen = "help"
            return
        if self.debug and self._debug_key(key):
            return
        {"room": self._key_room, "shop": self._key_shop,
         "settings": self._key_settings, "help": self._key_help}[self.screen](key)

    def _debug_key(self, key):
        if self.screen not in ("room", "shop"):
            return False
        if key == ord("$"):
            self.game.debug_add_money(DEBUG_CASH)
            self.flash(f"Debug: +{fmt_money(DEBUG_CASH)}")
        elif key in (ord("-"), ord("+"), ord("=")):
            g = self.game
            g.set_room_level(g.room_level + (-1 if key == ord("-") else 1),
                             *self._terminal_room_size())
            self.flash(f"Debug: room level {g.room_level}.")
        else:
            return False
        return True

    def _terminal_room_size(self):
        rows, cols = self.stdscr.getmaxyx()
        return room_size_for_terminal(cols, rows)

    def _key_room(self, key):
        c = _char(key)
        if c == "s":
            self.screen = "shop"
        elif c == "o":
            self.screen = "settings"
        elif c == "q":
            self.running = False
        elif c == "r" and self.debug:
            self.game.new_room(*self._terminal_room_size())
            room = self.game.room
            self.flash(f"Generated a new {room.width}x{room.height} room.")

    def _key_help(self, key):
        if key in BACK_KEYS:
            self.screen = self.help_return

    # --- shop ----------------------------------------------------------------------
    SHOP_TABS = ["Roombas", "Upgrades", "Rooms"]

    def shop_items(self):
        return [[ROOMBA], [SPEED, POWER], [ROOM]][self.shop_tab]

    def _set_tab(self, tab):
        self.shop_tab = tab % len(self.SHOP_TABS)
        self.shop_sel = 0

    def _key_shop(self, key):
        items = self.shop_items()
        c = _char(key)
        if key in BACK_KEYS:
            self.screen = "room"
        elif key == curses.KEY_UP or c == "w":
            self.shop_sel = max(0, self.shop_sel - 1)
        elif key == curses.KEY_DOWN or c == "s":
            self.shop_sel = min(max(0, len(items) - 1), self.shop_sel + 1)
        elif key in (9, ord("]"), curses.KEY_RIGHT):
            self._set_tab(self.shop_tab + 1)
        elif key in (curses.KEY_BTAB, ord("["), curses.KEY_LEFT):
            self._set_tab(self.shop_tab - 1)
        elif c in ("1", "2", "3"):
            self._set_tab(int(c) - 1)
        elif key in ENTER_KEYS and items:
            _, msg = self.game.buy(items[self.shop_sel], self._terminal_room_size())
            self.flash(msg, 3.0)

    # --- settings ------------------------------------------------------------------
    def settings_rows(self):
        s = self.game.settings
        rows = [
            ("Colors", "on" if s.colors else "off", "colors", None),
            ("Autosave", "on" if s.autosave else "off", "autosave", None),
            ("Autosave interval", f"{s.autosave_interval}s", "autosave_interval", AUTOSAVE_CHOICES),
            ("Offline rate", f"{s.offline_rate}%", "offline_rate", OFFLINE_CHOICES),
            ("Tick rate (FPS)", str(s.fps), "fps", FPS_CHOICES),
        ]
        if self.debug:
            rows.append(("Sim speed (debug)", f"x{s.sim_speed}", "sim_speed", SIM_SPEED_CHOICES))
        return rows

    def _key_settings(self, key):
        rows = self.settings_rows()
        c = _char(key)
        if key in BACK_KEYS:
            self.screen = "room"
        elif key == curses.KEY_UP or c == "w":
            self.settings_sel = max(0, self.settings_sel - 1)
        elif key == curses.KEY_DOWN or c == "s":
            self.settings_sel = min(len(rows) - 1, self.settings_sel + 1)
        elif key in (curses.KEY_LEFT, curses.KEY_RIGHT) or key in ENTER_KEYS:
            step = -1 if key == curses.KEY_LEFT else 1
            self._change_setting(rows[self.settings_sel], step)

    def _change_setting(self, row, step):
        _, _, attr, choices = row
        s = self.game.settings
        current = getattr(s, attr)
        if choices is None:
            setattr(s, attr, not current)
            return
        idx = min(range(len(choices)), key=lambda i: abs(choices[i] - current))
        setattr(s, attr, choices[(idx + step) % len(choices)])

    # --- drawing -------------------------------------------------------------------
    def draw(self):
        self.stdscr.erase()
        {"room": self._draw_room, "shop": self._draw_shop,
         "settings": self._draw_settings, "help": self._draw_help}[self.screen]()
        self.stdscr.refresh()

    def _draw_room(self):
        g, room = self.game, self.game.room
        h, w = self.stdscr.getmaxyx()
        money = fmt_money(g.money)
        self.put(0, 1, "CONSOLE ROOMBA", self.attr("accent", curses.A_BOLD))
        self.put(0, 18, money, self.attr("money", curses.A_BOLD))
        self.put(0, 18 + len(money) + 2,
                 f"+{g.income_per_sec:.1f}/s   Roombas {len(g.roombas)}/{MAX_ROOMBAS}"
                 f"   Speed {g.speed:.1f}   Power {g.power:.1f}")
        self.show_message(1)
        self._draw_grime_bar(h - 2, w)
        self.hint_bar(ROOM_HINT_DEBUG if self.debug else ROOM_HINT)
        need_w, need_h = room.width + UI_COLS, room.height + UI_ROWS
        if h < need_h or w < need_w:
            self.put(3, 1, f"Terminal too small: need {need_w}x{need_h}, have {w}x{h}.")
            return

        left, top = (w - room.width) // 2, 2
        rev = curses.A_REVERSE
        wall = self.attr("wall", rev) | rev
        obstacle = self.attr("obstacle", rev) | rev
        grime_attrs = [0] + [self.attr(f"grime{i}", (0, curses.A_DIM, 0, 0, curses.A_BOLD)[i])
                             for i in range(1, 5)]
        roomba_attr = self.attr("roomba", curses.A_BOLD)
        glyphs = glyph_cells(g.roomba_w, g.roomba_h)
        roomba_cells = {}
        for r in g.roombas:
            roomba_cells.update(zip(g.footprint(r), glyphs))

        for y in range(room.height):
            run, run_attr, run_x = [], None, 0
            for x in range(room.width):
                kind = room.kind[y][x]
                if (x, y) in roomba_cells:
                    ch, at = roomba_cells[(x, y)], roomba_attr
                elif kind == FLOOR:
                    level = grime_level(room.grime[y][x])
                    ch, at = GRIME_GLYPHS[level], grime_attrs[level]
                elif kind == OBSTACLE:
                    ch, at = "=", obstacle
                else:
                    ch, at = " ", wall
                if run and at != run_attr:
                    self.put(top + y, left + run_x, "".join(run), run_attr)
                    run = []
                if not run:
                    run_x, run_attr = x, at
                run.append(ch)
            self.put(top + y, left + run_x, "".join(run), run_attr)

    def _draw_grime_bar(self, y, w):
        """Total grime as a bar; '|' marks the grime level that unlocks the next room."""
        g = self.game
        frac = g.grime_fraction()
        label = f" Room {g.room_level}  Grime {frac:4.0%} "
        bar_w = w - len(label) - 2
        if bar_w < 8:
            self.put(y, 0, label)
            return
        self.put(y, 0, label, self.attr("accent", curses.A_BOLD))
        filled = min(bar_w, int(round(frac * bar_w)))
        mark = min(bar_w - 1, int(g.threshold * bar_w))
        under = g.can_advance()
        fill_attr = self.attr("money" if under else "bad", curses.A_BOLD) | curses.A_REVERSE
        x0 = len(label)
        self.put(y, x0 - 1, "[")
        for i in range(bar_w):
            if i == mark:
                ch, at = "|", curses.A_BOLD | (curses.A_REVERSE if i < filled else 0)
            elif i < filled:
                ch, at = " ", fill_attr
            else:
                ch, at = ".", curses.A_DIM
            self.put(y, x0 + i, ch, at)
        self.put(y, x0 + bar_w, "]")

    def _item_info(self, key):
        g = self.game
        if key == ROOM:
            if g.room_level >= MAX_ROOM_LEVEL:
                return f"Room {g.room_level}  (final room)", "There are no more rooms."
            nxt = g.room_level + 1
            return (f"Next Room: {nxt}",
                    "A fresh room. Clean this one past the marker on the grime bar first.")
        if key == ROOMBA:
            return (f"Add Roomba  (owned {len(g.roombas)}/{MAX_ROOMBAS})",
                    "Another roomba cleans independently and earns concurrently.")
        if key == SPEED:
            return (f"Drive Speed  (level {g.levels[SPEED]})",
                    f"Speed {g.speed:.1f} -> {g.speed + SPEED_STEP:.1f} tiles/s (all roombas)")
        return (f"Cleaning Power  (level {g.levels[POWER]})",
                f"Grime removed per tile touched: {g.power:.1f} -> {g.power + POWER_STEP:.1f}"
                " (all roombas)")

    def _draw_shop(self):
        g = self.game
        self.put(0, 1, "SHOP", self.attr("accent", curses.A_BOLD))
        self.put(0, 8, f"Money: {fmt_money(g.money)}", self.attr("money", curses.A_BOLD))
        x = 1
        for i, name in enumerate(self.SHOP_TABS):
            label = f" {i + 1}:{name} "
            self.put(2, x, label, curses.A_REVERSE if i == self.shop_tab else 0)
            x += len(label) + 1
        self.show_message(3)

        items = self.shop_items()
        for i, key in enumerate(items):
            name, effect = self._item_info(key)
            y, sel = 5 + i * 4, i == self.shop_sel
            self.put(y, 1, ">" if sel else " ", self.attr("accent"))
            self.put(y, 3, name, curses.A_BOLD if sel else 0)
            self.put(y + 1, 5, effect)
            if g.is_maxed(key):
                self.put(y + 2, 5, "MAXED", curses.A_DIM)
            else:
                cost = g.cost(key)
                afford = g.money >= cost
                self.put(y + 2, 5, f"Cost: {fmt_money(cost)}",
                         self.attr("money" if afford else "bad", curses.A_BOLD if afford else curses.A_DIM))
                if key == ROOM and not g.can_advance():
                    self.put(y + 3, 5, "Locked: clean more of this room first.",
                             self.attr("bad", curses.A_DIM))
        self.hint_bar("[Up/Down] Select  [Enter] Buy  [Tab/1-3] Category  [Esc] Back  [?] Help")

    def _draw_settings(self):
        rows = self.settings_rows()
        self.put(0, 1, "OPTIONS", self.attr("accent", curses.A_BOLD))
        for i, (label, value, _, _) in enumerate(rows):
            sel = i == self.settings_sel
            self.put(2 + i * 2, 1, ">" if sel else " ", self.attr("accent"))
            self.put(2 + i * 2, 3, f"{label:<22}", curses.A_BOLD if sel else 0)
            self.put(2 + i * 2, 26, f"< {value} >" if sel else f"  {value}")
        self.put(3 + len(rows) * 2, 3,
                 "Offline rate: share of live earnings gained while the game is closed.", curses.A_DIM)
        self.hint_bar("[Up/Down] Select  [Left/Right/Enter] Change  [Esc] Back  [?] Help")

    def _draw_help(self):
        for i, line in enumerate(HELP_TEXT):
            self.put(1 + i, 2, line, self.attr("accent", curses.A_BOLD) if line.isupper() else 0)
        self.hint_bar("[Esc/?] Back")

    # --- main loop -----------------------------------------------------------------
    def run(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.stdscr.keypad(True)
        last = last_save = time.monotonic()
        try:
            while self.running:
                s = self.game.settings
                self.stdscr.timeout(int(1000 / s.fps))
                self.handle_key(self.stdscr.getch())
                now = time.monotonic()
                dt = min(now - last, 0.5)  # a suspended terminal shouldn't fast-forward
                last = now
                self.game.update(dt * (s.sim_speed if self.debug else 1))
                if self.logger:
                    self.logger.tick()
                self.draw()
                if s.autosave and now - last_save >= s.autosave_interval:
                    self.save()
                    last_save = now
        finally:
            self.save()
            if self.logger:
                self.logger.close()
