import json
import math
import os
import tempfile
import time
import unittest

from console_roomba import game as G
from console_roomba.save import load_game, save_game


def new_game(seed=1):
    return G.Game(seed=seed)


class MovementTests(unittest.TestCase):
    def test_roombas_never_leave_open_floor_or_overlap(self):
        g = new_game()
        for _ in range(3):
            g.money = 1e9
            g.buy(G.ROOMBA)
        for _ in range(4000):
            g.update(0.05)
            cells = [c for r in g.roombas for c in g.footprint(r)]
            for c in cells:
                self.assertFalse(g.room.is_solid(*c), c)
            self.assertEqual(len(cells), len(set(cells)))

    def test_max_speed_does_not_tunnel(self):
        g = new_game()
        g.levels[G.SPEED] = G.SPEED_MAX_LEVEL
        for _ in range(6000):
            g.update(0.05)
            for r in g.roombas:
                for c in g.footprint(r):
                    self.assertFalse(g.room.is_solid(*c))

    def test_bonk_heading_rules(self):
        g = new_game()
        incoming = (1.0, 0.0)
        normal = (-1.0, 0.0)
        for _ in range(500):
            a = g._pick_heading(incoming, normal)
            vx, vy = math.cos(a), math.sin(a)
            self.assertGreaterEqual(vx * normal[0] + vy * normal[1], G.MIN_WALL_ANGLE - 1e-9)
            self.assertGreater(vx * incoming[0] + vy * incoming[1], G.REVERSAL_DOT)

    def test_roomba_covers_the_room(self):
        g = new_game()
        seen = set()
        for _ in range(20000):
            g.update(0.05)
            seen.update(g.footprint(g.roombas[0]))
        self.assertGreater(len(seen) / len(g.room.open_cells), 0.5)


def reachable_anchors(game):
    """Flood-fill every top-left position the roomba footprint can occupy."""
    start = G.cell_of(game.roombas[0].x, game.roombas[0].y)
    seen, stack = {start}, [start]
    while stack:
        x, y = stack.pop()
        for nxt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if nxt not in seen and game._fits(nxt, game.roombas[0]):
                seen.add(nxt)
                stack.append(nxt)
    return seen


class FootprintTests(unittest.TestCase):
    def sized_game(self, w, h, **kw):
        g = G.Game(seed=3, **kw)
        g.roomba_w, g.roomba_h = w, h
        g.roombas.clear()
        g.spawn_roomba()
        return g

    def test_default_is_2x2(self):
        g = new_game()
        self.assertEqual((G.ROOMBA_W, G.ROOMBA_H), (2, 2))
        self.assertEqual(len(g.footprint(g.roombas[0])), 4)

    def test_any_footprint_stays_legal(self):
        for w, h in ((1, 1), (2, 2), (4, 2), (3, 1)):
            g = self.sized_game(w, h)
            for _ in range(2):
                g.money = 1e9
                g.buy(G.ROOMBA)
            for _ in range(2000):
                g.update(0.05)
                cells = [c for r in g.roombas for c in g.footprint(r)]
                self.assertEqual(len(cells), len(set(cells)), (w, h))
                self.assertEqual(len(cells), len(g.roombas) * w * h)
                self.assertFalse(any(g.room.is_solid(*c) for c in cells), (w, h))

    def test_bigger_roomba_touches_more_tiles(self):
        earned = {}
        for size in ((1, 1), (2, 2), (4, 2)):
            g = self.sized_game(*size)
            g.room.grime_rate = 0
            g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
            g.update(60)
            earned[size] = g.lifetime_earned
        self.assertLess(earned[(1, 1)], earned[(2, 2)])
        self.assertLess(earned[(2, 2)], earned[(4, 2)])


class CleaningTests(unittest.TestCase):
    def test_every_touch_lowers_visual_level_at_base_power(self):
        g = new_game()
        for i in range(0, 401):
            grime = i / 100  # 0.00 .. 4.00
            g.room.grime[1][1] = grime
            before = G.grime_level(grime)
            g._touch(1, 1)
            after = G.grime_level(g.room.grime[1][1])
            if before > 0:
                self.assertLessEqual(after, before - 1, grime)
            else:
                self.assertEqual(after, 0)

    def test_power_never_below_one_level_and_max_clears_anything(self):
        g = new_game()
        self.assertGreaterEqual(g.power, G.MIN_CLEAN_PER_TOUCH)
        g.levels[G.POWER] = G.POWER_MAX_LEVEL
        self.assertGreaterEqual(g.power, G.MAX_GRIME)
        g.room.grime[1][1] = G.MAX_GRIME
        g._touch(1, 1)
        self.assertEqual(g.room.grime[1][1], 0)

    def test_power_upgrades_remove_more_grime_per_touch(self):
        g = new_game()
        g.room.grime[1][1] = G.MAX_GRIME
        g._touch(1, 1)
        base_left = g.room.grime[1][1]
        g.levels[G.POWER] = 2
        g.room.grime[1][1] = G.MAX_GRIME
        g._touch(1, 1)
        self.assertLess(g.room.grime[1][1], base_left)

    def test_every_tile_a_roomba_covers_is_cleaned_and_others_are_left_alone(self):
        for size in ((1, 1), (2, 2), (4, 2)):
            g = G.Game(seed=4, width=60, height=20)
            g.roomba_w, g.roomba_h = size
            g.roombas.clear()
            g.room.grime_rate = 0
            for x, y in g.room.open_cells:
                g.room.grime[y][x] = G.MAX_GRIME
            g.spawn_roomba()
            covered = set()
            for _ in range(1200):
                g.update(0.05)
                covered.update(g.footprint(g.roombas[0]))
            self.assertGreater(len(covered), 50)
            for x, y in g.room.open_cells:
                level = G.grime_level(g.room.grime[y][x])
                if (x, y) in covered:
                    self.assertLessEqual(level, 3, (size, x, y))
                else:
                    self.assertEqual(level, 4, (size, x, y))

    def test_placing_a_roomba_cleans_underneath_but_pays_nothing(self):
        g = new_game()
        g.money = 1000
        g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
        before = g.lifetime_earned
        g.buy(G.ROOMBA)
        new = g.roombas[-1]
        self.assertTrue(all(g.room.grime[y][x] < G.MAX_GRIME for x, y in g.footprint(new)))
        self.assertEqual(g.lifetime_earned, before)
        self.assertEqual(g.money, 1000 - 100)

    def test_touch_rate_estimate_is_realistic(self):
        g = G.Game(seed=9, width=79, height=21)
        g.room.grime_rate = 0
        g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
        e0 = g.lifetime_earned
        g.update(120)
        grime_per_sec = (g.lifetime_earned - e0) / G.VALUE_PER_GRIME / 120
        self.assertGreater(grime_per_sec, 0.5 * g.touch_rate())
        self.assertLess(grime_per_sec, 1.2 * g.touch_rate())


class RoomGenerationTests(unittest.TestCase):
    def test_terminal_size_mapping(self):
        self.assertEqual(G.room_size_for_terminal(80, 24), (79, 20))
        self.assertEqual(G.room_size_for_terminal(10, 5), (G.MIN_ROOM_W, G.MIN_ROOM_H))
        self.assertEqual(G.room_size_for_terminal(900, 900), (G.MAX_ROOM_W, G.MAX_ROOM_H))

    def test_generated_room_matches_requested_size_and_is_fully_reachable(self):
        for seed in range(15):
            for cols, rows in ((80, 24), (120, 40), (40, 14), (200, 60)):
                w, h = G.room_size_for_terminal(cols, rows)
                g = G.Game(seed=seed, width=w, height=h)
                self.assertEqual((g.room.width, g.room.height), (w, h))
                # Every open tile is covered by some reachable footprint position.
                covered = set()
                for ax, ay in reachable_anchors(g):
                    covered.update((ax + i, ay + j) for i in range(g.roomba_w) for j in range(g.roomba_h))
                self.assertEqual(covered, set(g.room.open_cells), (seed, cols, rows))

    def test_generation_adds_furniture(self):
        g = G.Game(seed=1, width=79, height=21)
        self.assertGreater(len(g.room.obstacles), 0)

    def test_new_room_keeps_progress_and_replaces_layout(self):
        g = new_game()
        g.money = 1e6
        g.buy(G.ROOMBA)
        g.buy(G.SPEED)
        money = g.money
        old = g.room
        g.new_room(100, 30)
        self.assertIsNot(g.room, old)
        self.assertEqual((g.room.width, g.room.height), (100, 30))
        self.assertEqual(g.money, money)
        self.assertEqual(g.levels[G.SPEED], 1)
        self.assertEqual(len(g.roombas), 2)
        cells = [c for r in g.roombas for c in g.footprint(r)]
        self.assertFalse(any(g.room.is_solid(*c) for c in cells))
        g.update(5)

    def test_default_room_is_fully_reachable(self):
        g = new_game()
        covered = set()
        for ax, ay in reachable_anchors(g):
            covered.update((ax + i, ay + j) for i in range(2) for j in range(2))
        self.assertEqual(covered, set(g.room.open_cells))


class EconomyTests(unittest.TestCase):
    def test_cleaning_earns_money_and_removes_grime(self):
        g = new_game()
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = 1.0  # leave headroom so regrowth is never capped
        before = g.room.total_grime()
        g.update(0.0 + 20)
        self.assertGreater(g.money, 0)
        self.assertAlmostEqual(g.money, g.lifetime_earned)
        self.assertGreater(g.income_per_sec, 0)
        # Grime removed + accumulated accounts for earnings.
        accumulated = g.room.grime_rate * 20 * len(g.room.open_cells)
        self.assertAlmostEqual(before + accumulated - g.money / G.VALUE_PER_GRIME,
                               g.room.total_grime(), delta=1.0)

    def test_grime_capped(self):
        g = new_game()
        g.roombas.clear()
        g.update(10000)
        self.assertLessEqual(max(max(row) for row in g.room.grime), G.MAX_GRIME)

    def test_buying(self):
        g = new_game()
        ok, _ = g.buy(G.SPEED)
        self.assertFalse(ok)
        g.money = 1000
        cost = g.cost(G.SPEED)
        self.assertTrue(g.buy(G.SPEED)[0])
        self.assertEqual(g.levels[G.SPEED], 1)
        self.assertAlmostEqual(g.money, 1000 - cost)
        self.assertTrue(g.buy(G.ROOMBA)[0])
        self.assertEqual(len(g.roombas), 2)

    def test_maxed(self):
        g = new_game()
        g.money = 1e12
        while not g.is_maxed(G.ROOMBA):
            self.assertTrue(g.buy(G.ROOMBA)[0])
        self.assertFalse(g.buy(G.ROOMBA)[0])
        self.assertEqual(len(g.roombas), G.MAX_ROOMBAS)


class ProgressionTests(unittest.TestCase):
    def test_rooms_start_near_max_grime(self):
        g = new_game()
        self.assertGreater(g.grime_fraction(), 0.85)

    def test_regrowth_rises_with_each_room(self):
        rates = [G.grime_rate_for_level(n) for n in range(1, 12)]
        self.assertEqual(rates, sorted(rates))
        self.assertEqual(len(set(rates)), len(rates))
        self.assertEqual(rates[0], G.BASE_GRIME_RATE)

    def test_threshold_starts_at_15_and_rises_1_percent_per_minute_to_25(self):
        self.assertAlmostEqual(G.progress_threshold(0), 0.15)
        self.assertAlmostEqual(G.progress_threshold(60), 0.16)
        self.assertAlmostEqual(G.progress_threshold(5 * 60), 0.20)
        self.assertAlmostEqual(G.progress_threshold(10 * 60), 0.25)
        self.assertAlmostEqual(G.progress_threshold(10**6), 0.25)

    def test_threshold_follows_time_in_level_and_resets_each_room(self):
        g = new_game()
        self.assertAlmostEqual(g.threshold, 0.15)
        g.roombas.clear()
        g.update(120)
        self.assertAlmostEqual(g.level_time, 120)
        self.assertAlmostEqual(g.threshold, 0.17)
        g.set_room_level(2)
        self.assertEqual(g.level_time, 0)
        self.assertAlmostEqual(g.threshold, 0.15)

    def test_level_time_persists_and_offline_counts(self):
        g = new_game()
        g.level_time = 321.0
        g2 = G.Game.from_dict(json.loads(json.dumps(g.to_dict())))
        self.assertEqual(g2.level_time, 321.0)
        g2.simulate_offline(1000)
        self.assertAlmostEqual(g2.level_time, 321.0 + 1000 * g2.settings.offline_rate / 100)

    def test_next_room_is_locked_until_grime_is_under_threshold(self):
        g = new_game()
        g.money = 1e6
        ok, msg = g.buy(G.ROOM)
        self.assertFalse(ok)
        self.assertIn("grime bar", msg)
        self.assertFalse(any(ch.isdigit() for ch in msg))
        self.assertEqual(g.room_level, 1)
        self.assertEqual(g.money, 1e6)
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = G.MAX_GRIME * (g.threshold + 0.01)
        self.assertFalse(g.can_advance())
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = G.MAX_GRIME * (g.threshold - 0.01)
        self.assertTrue(g.can_advance())

    def test_buying_next_room_costs_money_and_resets_room(self):
        g = new_game()
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = 0.0
        cost = g.cost(G.ROOM)
        g.money = cost - 1
        self.assertFalse(g.buy(G.ROOM)[0])
        g.money = cost + 5
        old_room = g.room
        self.assertTrue(g.buy(G.ROOM, (90, 25))[0])
        self.assertEqual(g.room_level, 2)
        self.assertAlmostEqual(g.money, 5)
        self.assertIsNot(g.room, old_room)
        self.assertEqual((g.room.width, g.room.height), (90, 25))
        self.assertEqual(g.room.grime_rate, G.grime_rate_for_level(2))
        self.assertGreater(g.grime_fraction(), 0.85)
        self.assertGreater(g.cost(G.ROOM), cost)
        self.assertGreaterEqual(len(g.roombas), 1)

    def test_room_costs_stay_low_next_to_a_rooms_payout(self):
        g = new_game()
        payout = len(g.room.open_cells) * G.MAX_GRIME * G.VALUE_PER_GRIME * 0.5
        self.assertLess(g.cost(G.ROOM), payout / 5)
        g.room_level = 10
        self.assertLess(g.cost(G.ROOM), payout)
        self.assertLess(G.ROOM_COST_GROWTH, 1.25)

    def test_final_room_cannot_advance(self):
        g = new_game()
        g.set_room_level(G.MAX_ROOM_LEVEL)
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = 0.0
        g.money = 1e12
        self.assertTrue(g.is_maxed(G.ROOM))
        self.assertFalse(g.buy(G.ROOM)[0])

    def test_set_room_level_clamps_and_applies_rate(self):
        g = new_game()
        g.set_room_level(0)
        self.assertEqual(g.room_level, 1)
        g.set_room_level(4)
        self.assertEqual(g.room.grime_rate, G.grime_rate_for_level(4))
        g.set_room_level(10**6)
        self.assertEqual(g.room_level, G.MAX_ROOM_LEVEL)

    def test_room_level_persists(self):
        g = new_game()
        g.set_room_level(7)
        g2 = G.Game.from_dict(json.loads(json.dumps(g.to_dict())))
        self.assertEqual(g2.room_level, 7)
        self.assertEqual(g2.room.grime_rate, G.grime_rate_for_level(7))
        data = g.to_dict()
        data["room_level"] = 10**9
        self.assertEqual(G.Game.from_dict(data).room_level, G.MAX_ROOM_LEVEL)
        data["room_level"] = -3
        self.assertEqual(G.Game.from_dict(data).room_level, 1)
        del data["room_level"]
        self.assertEqual(G.Game.from_dict(data).room_level, 1)


class GameLogTests(unittest.TestCase):
    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def test_log_records_session_events_and_snapshots(self):
        from console_roomba.gamelog import GameLogger, SNAPSHOT_INTERVAL
        with tempfile.TemporaryDirectory() as d:
            g = new_game()
            log = GameLogger(g, os.path.join(d, "debug"), offline={"elapsed": 60, "earned": 1, "effective": 9})
            log.start()
            self.assertIsNone(log.error)
            g.money = 1e5
            g.buy(G.SPEED)
            g.debug_add_money(10)
            for _ in range(int(SNAPSHOT_INTERVAL * 2 / 0.5) + 2):
                g.update(0.5)
                log.tick()
            for x, y in g.room.open_cells:
                g.room.grime[y][x] = 0.0
            g.update(0.1)
            self.assertTrue(g.buy(G.ROOM)[0])
            log.close()
            records = self.read(log.path)
        kinds = [r["event"] for r in records]
        self.assertEqual(kinds[0], "session_start")
        self.assertEqual(kinds[-1], "session_end")
        for kind in ("purchase", "debug_cash", "snapshot", "threshold_reached",
                     "room_advance", "room_new"):
            self.assertIn(kind, kinds)
        start = records[0]
        self.assertEqual(start["config"]["BASE_GRIME_RATE"], G.BASE_GRIME_RATE)
        self.assertEqual(start["offline"]["effective"], 9)
        snaps = [r for r in records if r["event"] == "snapshot"]
        self.assertGreaterEqual(len(snaps), 2)
        self.assertGreater(snaps[-1]["interval"]["touches_per_s"], 0)
        self.assertIn("next_cost", snaps[-1])
        advance = next(r for r in records if r["event"] == "room_advance")
        self.assertEqual(advance["summary"]["room_level"], 1)
        self.assertEqual(advance["summary"]["purchases"][0]["item"], G.SPEED)
        self.assertIsNotNone(advance["summary"]["eligible_at"])
        self.assertTrue(records[-1]["debug_used"])
        self.assertEqual(records[-1]["room_level"], 2)

    def test_unwritable_directory_disables_logging_quietly(self):
        from console_roomba.gamelog import GameLogger
        with tempfile.NamedTemporaryFile() as f:
            g = new_game()
            log = GameLogger(g, os.path.join(f.name, "sub"))
            log.start()
            self.assertIsNotNone(log.error)
            log.tick()
            log.close()
            g.update(1)

    def test_counters_match_money(self):
        g = new_game()
        g.update(60)
        self.assertAlmostEqual(g.grime_cleaned * G.VALUE_PER_GRIME, g.lifetime_earned)
        self.assertGreater(g.grime_regrown, 0)
        self.assertGreaterEqual(g.touches, g.touches_dirty)

    def test_debug_money_is_not_lifetime_earned(self):
        g = new_game()
        g.debug_add_money(10_000)
        self.assertEqual(g.money, 10_000)
        self.assertEqual(g.lifetime_earned, 0)
        self.assertTrue(g.debug_used)


class OfflineTests(unittest.TestCase):
    def test_offline_earns_less_than_live(self):
        live, off = new_game(), new_game()
        live.update(0)
        for _ in range(600):
            live.update(1.0)
        earned, eff = off.simulate_offline(600)
        self.assertAlmostEqual(eff, 600 * 0.15)
        self.assertGreater(earned, 0)
        self.assertLess(earned, live.money)

    def test_offline_scales_with_power_and_roombas(self):
        results = []
        for roombas, power in ((1, 0), (1, 3), (3, 3)):
            g = new_game()
            g.levels[G.POWER] = power
            for _ in range(roombas - 1):
                g.spawn_roomba()
            g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
            results.append(g.simulate_offline(60)[0])
        self.assertLess(results[0], results[1])
        self.assertLess(results[1], results[2])

    def test_offline_cap_and_zero_rate(self):
        g = new_game()
        _, eff = g.simulate_offline(10 ** 9)
        self.assertAlmostEqual(eff, G.OFFLINE_CAP_SECONDS * 0.15)
        g.settings.offline_rate = 0
        before = g.money
        g.simulate_offline(1000)
        self.assertEqual(g.money, before)


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "save.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_round_trip(self):
        g = new_game()
        g.money = 500
        g.buy(G.ROOMBA)
        g.buy(G.POWER)
        g.settings.colors = False
        g.settings.fps = 10
        g.update(5)
        save_game(g, self.path)
        loaded, elapsed, note = load_game(self.path, now=time.time() + 100)
        self.assertIsNone(note)
        self.assertAlmostEqual(elapsed, 100, delta=2)
        self.assertAlmostEqual(loaded.money, g.money)
        self.assertEqual(loaded.levels, g.levels)
        self.assertEqual(len(loaded.roombas), 2)
        self.assertFalse(loaded.settings.colors)
        self.assertEqual(loaded.settings.fps, 10)
        self.assertAlmostEqual(loaded.room.total_grime(), g.room.total_grime(), delta=1.0)

    def test_room_round_trips(self):
        g = G.Game(seed=5, width=90, height=30)
        save_game(g, self.path)
        loaded, _, note = load_game(self.path)
        self.assertIsNone(note)
        self.assertEqual((loaded.room.width, loaded.room.height), (90, 30))
        self.assertEqual(loaded.room.obstacles, g.room.obstacles)

    def test_old_save_without_room_uses_default_layout(self):
        data = new_game().to_dict()
        del data["room"]
        loaded = G.Game.from_dict(data)
        self.assertEqual((loaded.room.width, loaded.room.height), (G.ROOM_W, G.ROOM_H))

    def test_bad_room_rejected(self):
        data = new_game().to_dict()
        for bad in ({"width": 10 ** 6, "height": 20, "obstacles": []},
                    {"width": 62, "height": 20, "obstacles": [[0, 0, 5, 5]]},
                    {"width": 62, "height": 20, "obstacles": [[1, 1, "a", 2]]},
                    {"width": 62, "height": 20, "obstacles": "x"}):
            data["room"] = bad
            with self.assertRaises((ValueError, TypeError, KeyError)):
                G.Game.from_dict(data)

    def test_missing_save(self):
        self.assertEqual(load_game(self.path), (None, 0.0, None))

    def test_corrupt_saves_are_set_aside(self):
        os.makedirs(os.path.dirname(self.path))
        for bad in ("{not json", json.dumps({"version": 1}), json.dumps([1, 2]),
                    json.dumps({"version": 1, "saved_at": 1, "game": {"money": "x"}})):
            with open(self.path, "w") as f:
                f.write(bad)
            game, _, note = load_game(self.path)
            self.assertIsNone(game)
            self.assertIn("started fresh", note)
            self.assertFalse(os.path.exists(self.path))

    def test_hostile_values_are_clamped(self):
        g = new_game()
        data = g.to_dict()
        data["money"] = -50
        data["levels"] = {"speed": 9999, "power": -3}
        data["roombas"] = [{"x": 0, "y": 0, "angle": 0}] * 50  # inside a wall, duplicated
        data["settings"] = {"fps": 10 ** 9, "offline_rate": 100}
        loaded = G.Game.from_dict(data)
        self.assertEqual(loaded.money, 0)
        self.assertEqual(loaded.levels[G.SPEED], G.SPEED_MAX_LEVEL)
        self.assertEqual(loaded.levels[G.POWER], 0)
        self.assertLessEqual(len(loaded.roombas), G.MAX_ROOMBAS)
        self.assertEqual(loaded.settings.fps, 60)
        self.assertEqual(loaded.settings.offline_rate, 20)
        for r in loaded.roombas:
            for c in loaded.footprint(r):
                self.assertFalse(loaded.room.is_solid(*c))


if __name__ == "__main__":
    unittest.main()
