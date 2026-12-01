import io
import json
import os
import tempfile
import unittest

from console_roomba import game as G
from console_roomba import sim
from console_roomba.main import main

SHORT = 240.0       # game seconds; keeps tests quick


def records(path):
    out = []
    with open(path) as fh:
        for line in fh:
            rec = json.loads(line)
            rec.pop("wall", None)           # real-time fields legitimately differ between runs
            rec.pop("session_t", None)
            out.append(rec)
    return out


class SimTests(unittest.TestCase):
    def run_sim(self, directory, seed=1, size=(40, 16), duration=SHORT):
        return sim.run_sim1(seed=seed, size=size, log_dir=directory, duration=duration)

    def test_same_seed_is_identical_and_different_seed_differs(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.run_sim(d, seed=5)
            b = self.run_sim(d, seed=5)
            c = self.run_sim(d, seed=6)
            self.assertNotEqual(a["log_path"], b["log_path"])
            self.assertEqual(records(a["log_path"]), records(b["log_path"]))
            self.assertNotEqual(records(a["log_path"]), records(c["log_path"]))

    def test_stops_after_exactly_the_duration(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.run_sim(d)["game"]
            self.assertAlmostEqual(g.play_time, SHORT, places=6)

    def test_log_name_prefix_and_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            result = self.run_sim(d, seed=42, size=(48, 20))
            name = os.path.basename(result["log_path"])
            self.assertRegex(name, r"^sim1_seed42_wh48-20_session_\d{8}_\d{6}\.jsonl$")
            start = records(result["log_path"])[0]
            self.assertEqual(start["event"], "session_start")
            self.assertEqual(start["sim"]["seed"], 42)
            self.assertFalse(start["debug_flag"])
            self.assertEqual((start["room"]["width"], start["room"]["height"]), (48, 20))

    def test_buy_priority_room_then_roomba_then_upgrades(self):
        g = G.Game(seed=1, width=40, height=16)
        g.money = 1e12
        g.level_time = 1e6          # room clearable
        g.room.grime = [[0.0] * g.room.width for _ in range(g.room.height)]
        order = []
        g.on_event = lambda name, data: order.append(
            "room" if name == "room_advance" else data.get("item") if name == "purchase" else None)
        sim.buy_everything(g)
        order = [o for o in order if o]
        self.assertEqual([o for i, o in enumerate(order) if i == 0 or o != order[i - 1]],
                         ["room", "roomba", "speed", "power"])
        # the fresh room is too grimy to leave, so nothing is left to buy
        self.assertEqual(g.room_level, 2)
        self.assertTrue(all(g.is_maxed(k) for k in (G.ROOMBA, G.SPEED, G.POWER)))
        self.assertEqual(sim.buy_everything(g), 0)


class Sim2Tests(unittest.TestCase):
    def clearable_game(self):
        g = G.Game(seed=1, width=40, height=16)
        g.level_time = 1e6                          # threshold at its maximum
        g.room.grime = [[0.0] * g.room.width for _ in range(g.room.height)]
        return g

    def test_default_order_buys_every_upgrade_once(self):
        self.assertEqual(len(sim.SIM2_ORDER), G.MAX_ROOMBAS - 1 + G.SPEED_MAX_LEVEL + G.POWER_MAX_LEVEL)
        self.assertEqual(sim.parse_order(sim.SIM2_ORDER_CODE), sim.SIM2_ORDER)

    def test_parse_order_rejects_bad_codes(self):
        for code in ("", "RSPX", "R" * 7 + "S" * 15 + "P" * 5, "R" * 8 + "S" * 15 + "P" * 6):
            with self.assertRaises(ValueError):
                sim.parse_order(code)

    def test_never_skips_ahead_in_the_order(self):
        g = G.Game(seed=1, width=40, height=16)
        g.money = 90                                # speed (25) and power (30) affordable, roomba (100) not
        buyer = sim.OrderedBuyer((G.ROOMBA, G.SPEED, G.POWER))
        self.assertEqual(buyer(g), 0)
        self.assertEqual((len(g.roombas), g.levels[G.SPEED], g.levels[G.POWER]), (1, 0, 0))
        g.money = 100 + 25 + 30
        self.assertEqual(buyer(g), 3)
        self.assertEqual((len(g.roombas), g.levels[G.SPEED], g.levels[G.POWER]), (2, 1, 1))

    def test_room_is_bought_immediately_and_first(self):
        g = self.clearable_game()
        g.money = 40                                # exactly the room price; roomba (100) unaffordable
        events = []
        g.on_event = lambda name, data: events.append(name)
        buyer = sim.OrderedBuyer((G.ROOMBA,))
        self.assertEqual(buyer(g), 1)
        self.assertEqual(g.room_level, 2)
        self.assertEqual(events[0], "room_advance")
        g = self.clearable_game()
        g.money = 1e9
        order = []
        g.on_event = lambda name, data: order.append(data.get("item", name)) \
            if name in ("room_advance", "purchase") else None
        sim.OrderedBuyer((G.POWER, G.SPEED))(g)
        self.assertEqual(order, ["room_advance", "power", "speed"])

    def test_room_not_bought_when_unclearable_or_unaffordable(self):
        g = G.Game(seed=1, width=40, height=16)     # fresh room is full of grime
        g.money = 1e9
        sim.OrderedBuyer(())(g)
        self.assertEqual(g.room_level, 1)
        g = self.clearable_game()
        g.money = 39
        sim.OrderedBuyer(())(g)
        self.assertEqual(g.room_level, 1)

    def test_unbuyable_item_is_skipped_not_stalled(self):
        g = G.Game(seed=1, width=40, height=16)
        g.money = 1e9
        real_buy = g.buy
        g.buy = lambda key, *a: (False, "") if key == G.ROOMBA else real_buy(key, *a)
        buyer = sim.OrderedBuyer((G.ROOMBA, G.SPEED))
        self.assertEqual(buyer(g), 1)
        self.assertEqual((len(g.roombas), g.levels[G.SPEED]), (1, 1))

    def test_run_follows_the_order(self):
        order = sim.SIM2_ORDER
        with tempfile.TemporaryDirectory() as d:
            a = sim.run_sim2(seed=3, size=(40, 16), log_dir=d, duration=400.0)
            recs = records(a["log_path"])
            self.assertEqual(recs[0]["sim"]["name"], "ordered")
            self.assertEqual(recs[0]["sim"]["order"], sim.SIM2_ORDER_CODE)
            bought = [r["item"] for r in recs if r["event"] == "purchase"]
            self.assertGreater(len(bought), 3)
            self.assertEqual(bought, list(order[:len(bought)]))
            self.assertFalse(a["game"].debug_used)

class FakeScreen:
    """Just enough of a curses window for SimView/SimApp."""

    def __init__(self, rows=30, cols=80, keys=()):
        self.size, self.keys, self.text = (rows, cols), list(keys), {}
        self.draws = 0

    def getmaxyx(self):
        return self.size

    def erase(self):
        self.text = {}

    def refresh(self):
        self.draws += 1

    def addstr(self, y, x, text, attr=0):
        self.text[(y, x)] = text

    def getch(self):
        return self.keys.pop(0) if self.keys else -1

    def keypad(self, flag):
        pass

    def nodelay(self, flag):
        pass


class SimVisTests(unittest.TestCase):
    def view(self, screen, clock):
        from console_roomba.simvis import SimView
        return SimView(screen, "SIM 1", 60.0, fps=10, clock=clock)

    def test_watched_run_matches_unwatched_run(self):
        screen = FakeScreen(keys=[])
        now = [0.0]
        view = self.view(screen, lambda: now.__setitem__(0, now[0] + 0.2) or now[0])
        with tempfile.TemporaryDirectory() as d:
            plain = sim.run_sim1(seed=4, size=(40, 16), log_dir=d, duration=120.0)
            watched = sim.run_sim1(seed=4, size=(40, 16), log_dir=d, duration=120.0, watch=view)
            self.assertGreater(screen.draws, 5)
            self.assertFalse(watched["aborted"])
            self.assertEqual(records(plain["log_path"]), records(watched["log_path"]))

    def test_q_aborts_and_closes_the_log(self):
        screen = FakeScreen(keys=[ord("q")])
        view = self.view(screen, lambda: 1e9)
        with tempfile.TemporaryDirectory() as d:
            result = sim.run_sim1(seed=1, size=(40, 16), log_dir=d, duration=600.0, watch=view)
            self.assertTrue(result["aborted"])
            self.assertLess(result["game"].play_time, 600.0)
            self.assertEqual(records(result["log_path"])[-1]["event"], "session_end")


class SimCliTests(unittest.TestCase):
    def test_cli_runs_sim_without_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            # --sim must not need a tty, curses, or the save file
            import contextlib
            out = io.StringIO()
            sim.SIMS[1] = lambda **kw: sim.run_sim1(duration=60.0, **kw)
            try:
                with contextlib.redirect_stdout(out):
                    code = main(["--sim", "1", "--seed", "9", "--size", "40", "16", "--log-dir", d])
            finally:
                sim.SIMS[1] = sim.run_sim1
            self.assertEqual(code, 0)
            self.assertIn("seed 9, room 40x16", out.getvalue())
            self.assertIn("100%", out.getvalue())
            self.assertEqual(len(os.listdir(d)), 1)


if __name__ == "__main__":
    unittest.main()
