"""Curses front-end: the Room screen (with the shop overlay), Settings and Help screens."""

import curses
import os
import time

from .game import (
    ADVANCE_SECONDS, FLOOR, MAX_ROOMBAS, OBSTACLE, UI_COLS, UI_ROWS, fmt_money,
    grime_level, room_size_for_terminal,
)
from .save import save_game
from .shop import MENU_LABELS, MENUS, ROOMBA_MENUS, affordable, rows as shop_rows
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

ROOM_HINT = "  [O] Options  [?] Help  [Q] Quit"
ROOM_HINT_DEBUG = "  [O] Options  [R] New room  [-/+] Level  [$] Cash  [?] Help  [Q] Quit"
MENU_HINT = "  [Up/Down] Select  [Left/Right] Roomba  [Enter] OK  [Esc] Close"
DEBUG_CASH = 10_000

PANEL_W = 66                # shop overlay width, and its list height (odd: hovered row centered)
PANEL_VIEW = 5
FLICKER_SECONDS = 1.5       # gold flicker on a menu label that just became affordable
FLICKER_HZ = 8

HELP_TEXT = [
    "HOW IT WORKS",
    "Grime builds up on the floor. Your roombas wander on their own, clean the",
    "grime they roll over, and you earn money for every bit cleaned. Every tile a",
    "roomba touches gets at least one shade cleaner, leaving a trail. Spend money",
    "on more roombas and upgrades. Leave it running -- it also earns",
    "(at a reduced rate) while the game is closed.",
    "",
    "ROOMS",
    "The bar at the bottom shows how much grime is left in the room. Keep it below",
    "the '|' marker for 3 seconds and you move on to the next room automatically.",
    "The bar's colored fill shows that countdown; it drains slowly if the grime",
    "climbs back over the marker. The marker creeps up the longer you stay in a",
    "room. Each new room starts filthy and is harder to keep clean, but pays more.",
    "",
    "SHOP (bottom of the Room screen)",
    "  1 Buy      pick a roomba type (some unlock as you reach further rooms)",
    "  2 Upgrade  Left/Right picks a roomba, Up/Down picks its upgrade",
    "  3 Manage   Left/Right picks a roomba, Up/Down picks an action (Sell)",
    "  A menu label turns green when you can afford something in it.",
    "  Enter confirms, the same number or Esc closes the menu.",
    "",
    "KEYS",
    "  1 2 3      Shop menus        O   Options",
    "  ?          Help (toggle)     Q   Quit (saves)",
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
        self.menu = None                            # open shop menu, or None
        self.menu_sel = {m: 0 for m in MENUS}       # hovered row per menu
        self.roomba_sel = 0                         # roomba the Upgrade/Manage menus act on
        self.afford = None                          # menu -> affordable, as of the last draw
        self.flicker_until = {m: 0.0 for m in MENUS}
        self.settings_sel = 0
        self.message = notice or ""
        self.message_until = time.monotonic() + 12 if notice else 0.0
        self.pairs = {}
        self._init_colors()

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
                "gold": curses.COLOR_YELLOW,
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
                     "roomba": curses.A_BOLD, "accent": curses.A_BOLD, "money": curses.A_BOLD,
                     "gold": curses.A_BOLD}
            return self.pairs[name] | extra.get(name, 0)
        return mono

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
        {"room": self._key_room, "settings": self._key_settings,
         "help": self._key_help}[self.screen](key)

    def _debug_key(self, key):
        if self.screen != "room":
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
        if c in ("1", "2", "3"):
            self._toggle_menu(MENUS[int(c) - 1])
        elif self.menu and self._key_menu(key):
            pass
        elif c == "o":
            self.menu = None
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

    def _toggle_menu(self, menu):
        self.menu = None if self.menu == menu else menu

    def selected_roomba(self):
        roombas = self.game.roombas
        self.roomba_sel = max(0, min(self.roomba_sel, len(roombas) - 1))
        return roombas[self.roomba_sel]

    def menu_rows(self):
        roomba = self.selected_roomba() if self.menu in ROOMBA_MENUS else None
        return shop_rows(self.game, self.menu, roomba)

    def _key_menu(self, key):
        """Keys while a shop menu is open. Returns False for keys it doesn't use."""
        c = _char(key)
        count = len(self.game.roombas)
        if key in BACK_KEYS:
            self.menu = None
        elif key == curses.KEY_UP or c == "w":
            self.menu_sel[self.menu] = max(0, self.menu_sel[self.menu] - 1)
        elif key == curses.KEY_DOWN or c == "s":
            last = len(self.menu_rows()) - 1
            self.menu_sel[self.menu] = min(last, self.menu_sel[self.menu] + 1)
        elif self.menu in ROOMBA_MENUS and (key == curses.KEY_LEFT or c == "a"):
            self.roomba_sel = (self.roomba_sel - 1) % count
        elif self.menu in ROOMBA_MENUS and (key == curses.KEY_RIGHT or c == "d"):
            self.roomba_sel = (self.roomba_sel + 1) % count
        elif key in ENTER_KEYS:
            rows = self.menu_rows()
            _, msg = rows[min(self.menu_sel[self.menu], len(rows) - 1)].run()
            self.flash(msg, 3.0)
        else:
            return False
        return True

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

    def draw(self):
        self.stdscr.erase()
        {"room": self._draw_room, "settings": self._draw_settings,
         "help": self._draw_help}[self.screen]()
        self.stdscr.refresh()

    def _draw_room(self):
        g, room = self.game, self.game.room
        h, w = self.stdscr.getmaxyx()
        money = fmt_money(g.money)
        self.put(0, 1, "CONSOLE ROOMBA", self.attr("accent", curses.A_BOLD))
        self.put(0, 18, money, self.attr("money", curses.A_BOLD))
        self.put(0, 18 + len(money) + 2,
                 f"+{g.income_per_sec:.1f}/s   Roombas {len(g.roombas)}/{MAX_ROOMBAS}")
        self.show_message(1)
        self._draw_grime_bar(h - 2, w)
        self.room_hint_bar()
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
        chosen = self.selected_roomba() if self.menu in ROOMBA_MENUS else None
        roomba_cells = {}
        for r in g.roombas:
            at = roomba_attr | rev if r is chosen else roomba_attr
            glyphs = glyph_cells(r.width, r.height)
            roomba_cells.update((cell, (ch, at)) for cell, ch in zip(g.footprint(r), glyphs))

        for y in range(room.height):
            run, run_attr, run_x = [], None, 0
            for x in range(room.width):
                kind = room.kind[y][x]
                if (x, y) in roomba_cells:
                    ch, at = roomba_cells[(x, y)]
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
        if self.menu:
            self._draw_overlay(h, w)

    def _update_afford(self):
        """Track which menus have something affordable; a menu that just became affordable
        flickers."""
        now = time.monotonic()
        current = {m: affordable(self.game, m) for m in MENUS}
        if self.afford is not None:
            for m in MENUS:
                if current[m] and not self.afford[m]:
                    self.flicker_until[m] = now + FLICKER_SECONDS
        self.afford = current
        return now

    def _menu_label_attr(self, menu, now):
        rev = curses.A_REVERSE
        if menu == self.menu:
            return curses.A_BOLD
        if not self.afford[menu]:
            return 0
        if now < self.flicker_until[menu] and int(now * FLICKER_HZ) % 2 == 0:
            return self.attr("gold", curses.A_BOLD) | rev
        return self.attr("money", curses.A_BOLD | curses.A_UNDERLINE) | rev

    def room_hint_bar(self):
        """Bottom bar: the shop menu labels (green when affordable), then the other keys."""
        h, w = self.stdscr.getmaxyx()
        now = self._update_afford()
        bar = self.attr("accent", curses.A_REVERSE) | curses.A_REVERSE
        self.put(h - 1, 0, " " * (w - 1), bar)
        x = 0
        for i, menu in enumerate(MENUS, start=1):
            label = f" [{i}] {MENU_LABELS[menu]} "
            self.put(h - 1, x, label, self._menu_label_attr(menu, now))
            x += len(label)
        if self.menu:
            hint = MENU_HINT
        else:
            hint = ROOM_HINT_DEBUG if self.debug else ROOM_HINT
        self.put(h - 1, x, hint, bar)

    def _draw_overlay(self, h, w):
        """The open shop menu: a short vertical list above the grime bar, hovered row centered."""
        g = self.game
        rows = self.menu_rows()
        sel = min(self.menu_sel[self.menu], len(rows) - 1)
        self.menu_sel[self.menu] = sel
        view = PANEL_VIEW if h >= 18 else 3 if h >= 13 else 1
        half = view // 2
        pw = min(PANEL_W, w - 2)
        x0 = (w - pw) // 2
        bottom = h - 3                      # last row of the room, just above the grime bar
        title_y, desc_y = bottom - view - 1, bottom
        center_y = title_y + 1 + half
        blank = " " * pw
        for y in range(title_y, bottom + 1):
            self.put(y, x0, blank)

        title = f" {MENU_LABELS[self.menu].upper()}"
        if self.menu in ROOMBA_MENUS:
            r = self.selected_roomba()
            title += f"   < Roomba {self.roomba_sel + 1}/{len(g.roombas)}: {r.kind.name} >"
        money = fmt_money(g.money) + " "
        bar = self.attr("accent", curses.A_REVERSE) | curses.A_REVERSE
        self.put(title_y, x0, title.ljust(pw - len(money)) + money, bar)

        styles = {"afford": self.attr("money", curses.A_BOLD),
                  "poor": 0, "normal": 0,
                  "locked": curses.A_DIM, "maxed": curses.A_DIM}
        for i, row in enumerate(rows):
            y = center_y + i - sel
            if not title_y < y < bottom:
                continue
            hovered = i == sel
            at = styles[row.state] | (curses.A_BOLD if hovered else 0)
            if not hovered and row.state in ("poor", "normal"):
                at |= curses.A_DIM
            self.put(y, x0, ">" if hovered else " ", self.attr("accent", curses.A_BOLD))
            self.put(y, x0 + 2, row.name, at)
            self.put(y, x0 + pw - len(row.price) - 2, row.price, at)
        self.put(desc_y, x0 + 2, rows[sel].desc[:pw - 4], curses.A_DIM)

    def _draw_grime_bar(self, y, w):
        """Total grime as a bar; '|' marks the grime level that unlocks the next room.

        The room timer is a color shift over the leftmost part of the bar (same glyphs, so the
        grime level and marker stay readable): it fills while under the marker, drains otherwise.
        """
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
        timed = min(bar_w, int(g.advance_progress / ADVANCE_SECONDS * bar_w))
        under = g.can_advance()
        fill_attr = self.attr("money" if under else "bad", curses.A_BOLD) | curses.A_REVERSE
        timer_attr = self.attr("accent", curses.A_BOLD | curses.A_UNDERLINE)
        x0 = len(label)
        self.put(y, x0 - 1, "[")
        for i in range(bar_w):
            if i == mark:
                ch, at = "|", curses.A_BOLD | (curses.A_REVERSE if i < filled else 0)
            elif i < filled:
                ch, at = " ", fill_attr
            else:
                ch, at = ".", curses.A_DIM
            if i < timed:
                at = timer_attr | (curses.A_REVERSE if i < filled else 0)
            self.put(y, x0 + i, ch, at)
        self.put(y, x0 + bar_w, "]")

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

    def run(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.stdscr.keypad(True)
        # Rooms are entered automatically, so new ones follow the current terminal size.
        self.game.room_size_provider = self._terminal_room_size
        last = last_save = time.monotonic()
        try:
            while self.running:
                s = self.game.settings
                self.stdscr.timeout(int(1000 / s.fps))
                self.handle_key(self.stdscr.getch())
                now = time.monotonic()
                dt = min(now - last, 0.5)  # a suspended terminal shouldn't fast-forward
                last = now
                level = self.game.room_level
                self.game.update(dt * (s.sim_speed if self.debug else 1))
                if self.game.room_level > level:
                    self.flash(f"Room clean! Welcome to room {self.game.room_level}.")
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
