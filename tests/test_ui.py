import curses
import unittest

from console_roomba import game as G
from console_roomba.ui import App

DOWN, RIGHT, LEFT, ENTER, ESC = curses.KEY_DOWN, curses.KEY_RIGHT, curses.KEY_LEFT, 10, 27


class FakeScreen:
    """Just enough of a curses window to draw into: records (y, x) -> (text, attr)."""

    def __init__(self, rows=30, cols=100):
        self.size, self.cells = (rows, cols), {}

    def getmaxyx(self):
        return self.size

    def erase(self):
        self.cells = {}

    def refresh(self):
        pass

    def addstr(self, y, x, text, attr=0):
        self.cells[(y, x)] = (text, attr)


def new_app(money=0.0):
    game = G.Game(seed=1, width=40, height=16)
    game.money = money
    return App(FakeScreen(), game, save_path=None)


def press(app, *keys):
    for key in keys:
        app.handle_key(ord(key) if isinstance(key, str) else key)


class ShopMenuTests(unittest.TestCase):
    def test_number_keys_toggle_and_switch_menus(self):
        app = new_app()
        press(app, "1")
        self.assertEqual(app.menu, "buy")
        press(app, "2")
        self.assertEqual(app.menu, "upgrade")
        press(app, "2")
        self.assertIsNone(app.menu)
        press(app, "3", ESC)
        self.assertIsNone(app.menu)

    def test_buy_menu_buys_and_refuses_locked_types(self):
        app = new_app(money=1e6)
        press(app, "1", ENTER)
        self.assertEqual([r.type for r in app.game.roombas], ["standard", "standard"])
        press(app, DOWN, ENTER)                     # boomba is locked at room 1
        self.assertEqual(len(app.game.roombas), 2)
        self.assertIn("unlocks", app.message)
        app.game.best_room = 10
        press(app, ENTER)
        self.assertEqual(app.game.roombas[-1].type, G.BOOMBA)
        self.assertEqual(app.menu, "buy")

    def test_upgrade_menu_upgrades_the_selected_roomba_only(self):
        app = new_app(money=1e6)
        app.game.buy_roomba()
        press(app, "2", RIGHT, DOWN, ENTER)         # second roomba, second upgrade (power)
        first, second = app.game.roombas
        self.assertEqual((first.speed_level, first.power_level), (0, 0))
        self.assertEqual((second.speed_level, second.power_level), (0, 1))
        press(app, RIGHT)                           # wraps to the first
        self.assertEqual(app.roomba_sel, 0)
        press(app, LEFT)
        self.assertEqual(app.roomba_sel, 1)

    def test_manage_menu_sells_the_selected_roomba(self):
        app = new_app(money=1e6)
        app.game.buy_roomba()
        keep = app.game.roombas[0]
        press(app, "3", RIGHT, ENTER)
        self.assertEqual(app.game.roombas, [keep])
        press(app, ENTER)                           # the last roomba can't be sold
        self.assertEqual(app.game.roombas, [keep])

    def test_menu_labels_turn_affordable_and_flicker(self):
        app = new_app()
        screen = app.stdscr

        def label_attr(text):
            app.draw()
            return next(a for t, a in screen.cells.values() if text in t)

        self.assertFalse(label_attr("[1] Buy") & curses.A_UNDERLINE)
        app.game.money = 1e6
        label_attr("[1] Buy")
        self.assertGreater(app.flicker_until["buy"], 0)
        self.assertGreater(app.flicker_until["upgrade"], 0)
        self.assertEqual(app.flicker_until["manage"], 0)
        app.flicker_until = {m: 0.0 for m in app.flicker_until}     # the flicker alternates colors
        self.assertTrue(label_attr("[1] Buy") & curses.A_UNDERLINE)

    def test_overlay_draws_every_menu_on_a_small_terminal(self):
        app = new_app(money=1e6)
        app.game.best_room = G.MAX_ROOM_LEVEL
        for type_key in (G.STANDARD, G.BOOMBA, G.JUUMBA):
            app.game.buy_roomba(type_key)
        for rows in (30, 16, 12):
            app.stdscr.size = (rows, 100)
            for key in "123":
                press(app, key)
                for _ in app.game.roombas:     # each type has its own rows and glyph
                    app.draw()
                    press(app, RIGHT)
                press(app, key)


if __name__ == "__main__":
    unittest.main()
