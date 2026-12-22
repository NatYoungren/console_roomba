import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "dev_tools"))

from console_roomba import game as G  # noqa: E402
from console_roomba.gamelog import GameLogger  # noqa: E402

import analyze_log  # noqa: E402
import compare_logs  # noqa: E402
from logparse import load_log  # noqa: E402
from metrics import Formulas, _equip, analyze, clean, crossing, interp  # noqa: E402


def play_session(directory, seconds=1500, seed=3):
    """Play a short automated session on a small room and return the log path."""
    game = G.Game(seed=seed, width=40, height=16)
    logger = GameLogger(game, directory)
    logger.start()
    game.money = 5000.0                      # plain assignment: not flagged as debug money
    sold = False
    for i in range(int(seconds / 0.5)):
        game.update(0.5)
        logger.tick()
        if i % 10 == 0:
            game.buy_roomba()
            for key in (G.POWER, G.SPEED):
                lowest = min(game.roombas, key=lambda r: r.level(key))
                game.buy_upgrade(lowest, key)
        if not sold and len(game.roombas) >= 3:
            sold = game.sell_roomba(game.roombas[0])[0]     # exercises index shifts after a sale
    logger.close()
    return logger.path


class DevToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = play_session(cls.tmp.name)
        cls.summary, cls.rows, cls.stints = analyze(load_log(cls.path))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_run_totals_match_log(self):
        log = load_log(self.path)
        final = log.end["snapshot"]
        run = self.summary["run"]
        self.assertTrue(run["session_ended_cleanly"])
        self.assertEqual(run["final_room_level"], final["room_level"])
        self.assertAlmostEqual(run["lifetime_earned"], final["lifetime_earned"], places=3)
        self.assertEqual(len(self.rows), len(log.snapshots))

    def test_rooms_cover_whole_run(self):
        rooms = self.summary["rooms"]
        self.assertGreaterEqual(len(rooms), 1)
        self.assertEqual([r["room_level"] for r in rooms], sorted(r["room_level"] for r in rooms))
        self.assertAlmostEqual(sum(r["earned"] for r in rooms), self.summary["run"]["lifetime_earned"],
                               delta=1e-3 * max(1.0, self.summary["run"]["lifetime_earned"]))
        for r in rooms[:-1]:
            self.assertTrue(r["complete"])
        for prev, cur in zip(rooms, rooms[1:]):
            self.assertAlmostEqual(prev["end_play_time"], cur["start_play_time"], places=3)

    def test_upgrades_and_economy(self):
        log = load_log(self.path)
        ups = self.summary["upgrades"]
        self.assertEqual(len(ups), len(log.purchases))
        for u in ups:
            self.assertGreater(u["capacity_multiplier"], 1.0)
            self.assertGreaterEqual(u["money_before"], u["cost"])
        spent = sum(u["cost"] for u in ups)
        self.assertEqual(self.summary["economy"]["total_spent"], spent)

    def test_final_equipment_matches_log(self):
        final = load_log(self.path).end["snapshot"]["equipment"]
        eq = self.summary["run"]["final_equipment"]
        self.assertEqual(eq, {"roomba": len(final), "speed": [e["speed_level"] for e in final],
                              "power": [e["power_level"] for e in final]})
        self.assertEqual(self.summary["rooms"][-1]["equipment_exit"], eq)

    def test_capacity_formula_matches_logged_capacity(self):
        log = load_log(self.path)
        snap = log.end["snapshot"]
        self.assertAlmostEqual(Formulas(log).capacity(_equip(snap)), snap["capacity_est"], places=6)

    def test_projection_covers_every_room(self):
        self.assertEqual(len(self.summary["projection"]["rows"]), G.MAX_ROOM_LEVEL)

    def test_summary_is_json_serialisable(self):
        json.dumps(clean(self.summary), allow_nan=False)

    def test_cli_writes_outputs_without_plots(self):
        out = analyze_log.run(self.path, plots=False, quiet=True)
        self.assertEqual(out, analyze_log.analysis_dir(self.path))
        for name in ("summary.json", "report.md", "timeseries.csv", "rooms.csv", "upgrades.csv",
                     "milestones.csv", "projection.csv"):
            self.assertTrue(os.path.getsize(os.path.join(out, name)) > 0, name)
        with open(os.path.join(out, "summary.json")) as fh:
            data = json.load(fh)
        self.assertIn("glossary", data)
        self.assertIn("observations", data)

    def test_truncated_log_still_analyses(self):
        broken = os.path.join(self.tmp.name, "session_broken.jsonl")
        with open(self.path) as src, open(broken, "w") as dst:
            lines = src.readlines()
            dst.writelines(lines[:-2])           # drop session_end + last record
            dst.write('{"event":"snapshot","play_ti')   # torn write
        summary, rows, _ = analyze(load_log(broken))
        self.assertFalse(summary["run"]["session_ended_cleanly"])
        self.assertTrue(any("malformed" in w for w in summary["run"]["warnings"]))
        self.assertGreater(len(rows), 0)

    def test_compare_logs(self):
        out = os.path.join(self.tmp.name, "cmp")
        compare_logs.main([self.path, self.path, "--out-dir", out, "--no-plots"])
        with open(os.path.join(out, "comparison.json")) as fh:
            data = json.load(fh)
        self.assertGreaterEqual(len(data["milestones"]), 1)


class HelperTests(unittest.TestCase):
    def test_interp_and_crossing(self):
        pts = [(0, 0), (10, 100), (20, 200)]
        self.assertEqual(interp(pts, 5), 50)
        self.assertEqual(interp(pts, 99), 200)
        self.assertEqual(crossing(pts, 150), 15)
        self.assertIsNone(crossing(pts, 500))


if __name__ == "__main__":
    unittest.main()
