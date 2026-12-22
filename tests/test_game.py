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


def open_game(type_key, x, y, angle):
    """A 30x12 empty room, fully clean, with one roomba of `type_key` placed by hand."""
    g = G.Game(seed=1, room=G.Room(30, 12, []))
    g.roombas.clear()
    r = g.spawn_roomba(type_key)
    r.x, r.y, r.angle = float(x), float(y), angle
    g.room.grime_rate = 0
    g.room.grime = [[0.0] * 30 for _ in range(12)]
    return g, r


class TypeBehaviorTests(unittest.TestCase):
    def test_juumba_headings_are_8_way_and_still_obey_bonk_rules(self):
        g = new_game()
        incoming, normal = (1.0, 0.0), (-1.0, 0.0)
        for _ in range(200):
            a = g._pick_heading(incoming, normal, octant_bias=1.0)
            self.assertAlmostEqual(a / (math.pi / 4), round(a / (math.pi / 4)))
            self.assertGreaterEqual(math.cos(a) * normal[0], G.MIN_WALL_ANGLE - 1e-9)

    def test_redirect_turns_towards_the_densest_line_of_sight_on_a_timer(self):
        g, r = open_game(G.JUUMBA, 5, 4, math.pi)       # centre cell (6, 5), facing a wall
        for x in range(10, 25):
            g.room.grime[5][x] = G.MAX_GRIME            # a dirty strip to the east
        g._step_roomba(r, G.SIM_STEP)
        self.assertAlmostEqual(r.angle, math.pi)        # no redirect upgrade: heading untouched
        r.redirect_level = 1
        g._step_roomba(r, G.SIM_STEP)
        self.assertAlmostEqual(r.angle, 0.0)
        r.angle = math.pi
        g._step_roomba(r, G.SIM_STEP)
        self.assertAlmostEqual(r.angle, math.pi)        # timer not yet due
        r.redirect_timer = 0
        g._step_roomba(r, G.SIM_STEP)
        self.assertAlmostEqual(r.angle, 0.0)
        self.assertLess(r.redirect_interval_at(5), r.redirect_interval_at(1))

    def test_boomba_bursts_on_a_timer_not_on_bounces_by_default(self):
        g, r = open_game(G.BOOMBA, 0.55, 5, math.pi)    # about to hit the west wall
        g.room.grime = [[G.MAX_GRIME] * 30 for _ in range(12)]
        g._step_roomba(r, G.SIM_STEP)
        self.assertEqual(g.room.grime[5][1], G.MAX_GRIME)       # bounced, no burst
        r.x, r.y, r.angle = 15.0, 5.0, math.pi / 2
        r.speed_level = 0
        r.pulse_timer = G.SIM_STEP
        g._step_roomba(r, G.SIM_STEP)
        radius = r.aoe_radius_at(0)
        self.assertEqual(g.room.grime[5][15 + int(radius)], G.MAX_GRIME - G.BASE_POWER)
        self.assertEqual(g.room.grime[5][16 + int(radius)], G.MAX_GRIME)
        self.assertEqual(g.room.grime[5 + 3][15], G.MAX_GRIME)  # cells are ~2x taller than wide
        self.assertGreater(g.money, 0)
        self.assertEqual(g.touches, 0)                          # a burst is not a touch
        self.assertLess(r.pulse_interval_at(G.PULSE_MAX_LEVEL), r.pulse_interval_at(0))

    def test_burst_size_and_strength_upgrades(self):
        g, r = open_game(G.BOOMBA, 15, 5, 0.0)
        g.room.grime = [[G.MAX_GRIME] * 30 for _ in range(12)]
        r.aoe_size_level, r.aoe_power_level = G.AOE_SIZE_MAX_LEVEL, G.AOE_POWER_MAX_LEVEL
        g._burst(r)
        self.assertEqual(g.room.grime[5][15 + int(r.aoe_radius_at(r.aoe_size_level))], 0)

    def test_collide_upgrade_adds_bursts_on_bounces_and_resets_the_timer(self):
        g, r = open_game(G.BOOMBA, 0.55, 5, math.pi)
        r.collide_level = 1
        r.pulse_level = 2
        r.pulse_timer = 1.0
        g.room.grime = [[G.MAX_GRIME] * 30 for _ in range(12)]
        g._step_roomba(r, G.SIM_STEP)
        self.assertEqual(g.room.grime[5][1 + int(r.aoe_radius_at(0))], G.MAX_GRIME - G.BASE_POWER)
        self.assertEqual(r.pulse_timer, r.pulse_interval_at(2))

    def test_bump_upgrade_scales_only_bounces_off_other_roombas(self):
        g = new_game()
        g.money, g.best_room = 1e9, G.MAX_ROOM_LEVEL
        g.buy_roomba(G.BOOMBA)
        boomba = g.roombas[-1]
        self.assertFalse(g.buy_upgrade(boomba, G.BUMP)[0])      # needs Collide first
        self.assertTrue(g.buy_upgrade(boomba, G.COLLIDE)[0])
        self.assertFalse(g.buy_upgrade(boomba, G.COLLIDE)[0])   # single level
        mults = []
        while g.buy_upgrade(boomba, G.BUMP)[0]:
            mults.append(boomba.bump_mult_at(boomba.bump_level))
        self.assertEqual(mults, [1.5, 1.75, 2.0])

        reach = {}
        for blocker in ("roomba", "wall"):
            g, r = open_game(G.BOOMBA, 5.4, 5, 0.0)
            r.collide_level, r.bump_level = 1, G.BUMP_MAX_LEVEL
            if blocker == "roomba":
                self.assertTrue(g.spawn_roomba(G.STANDARD))
                other = g.roombas[-1]
                other.x, other.y = 6.0, 5.0     # right in the boomba's way
            else:
                r.x = 28.4
            g.room.grime = [[G.MAX_GRIME] * 30 for _ in range(12)]
            g._step_roomba(r, G.SIM_STEP)
            reach[blocker] = sum(v < G.MAX_GRIME for v in g.room.grime[5])
        self.assertGreater(reach["roomba"], reach["wall"])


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


def game_with(type_key, seed=3):
    """A generated room (sized for every unlocked type) holding only one roomba of `type_key`."""
    g = G.Game(seed=seed, width=60, height=24)
    g.best_room = G.MAX_ROOM_LEVEL
    g.new_room(60, 24, cause="test")
    g.roombas.clear()
    g.spawn_roomba(type_key)
    return g


class FootprintTests(unittest.TestCase):
    def test_any_footprint_stays_legal(self):
        for type_key in G.ROOMBA_TYPES:
            for speed in (0, G.SPEED_MAX_LEVEL):      # max speed must not tunnel through walls
                g = game_with(type_key)
                g.roombas[0].speed_level = speed
                for other in G.ROOMBA_TYPES:          # mixed sizes must not overlap each other
                    g.spawn_roomba(other, speed_level=speed)
                for _ in range(1500):
                    g.update(0.05)
                    cells = [c for r in g.roombas for c in g.footprint(r)]
                    self.assertEqual(len(cells), len(set(cells)), (type_key, speed))
                    self.assertEqual(len(cells), sum(r.width * r.height for r in g.roombas))
                    self.assertFalse(any(g.room.is_solid(*c) for c in cells), (type_key, speed))

    def test_bigger_roomba_touches_more_tiles(self):
        earned = {}
        for type_key in (G.STANDARD, G.JUUMBA):
            g = game_with(type_key)
            g.room.grime_rate = 0
            g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
            g.update(60)
            earned[type_key] = g.lifetime_earned / g.roombas[0].speed
        self.assertLess(earned[G.STANDARD], earned[G.JUUMBA])


class CleaningTests(unittest.TestCase):
    def test_every_touch_lowers_visual_level_at_base_power(self):
        g = new_game()
        for i in range(0, 401):
            grime = i / 100  # 0.00 .. 4.00
            g.room.grime[1][1] = grime
            before = G.grime_level(grime)
            g._touch(1, 1, G.BASE_POWER)
            after = G.grime_level(g.room.grime[1][1])
            if before > 0:
                self.assertLessEqual(after, before - 1, grime)
            else:
                self.assertEqual(after, 0)

    def test_power_never_below_one_level_and_max_clears_anything(self):
        g = new_game()
        r = g.roombas[0]
        self.assertGreaterEqual(r.power, G.MIN_CLEAN_PER_TOUCH)
        r.power_level = G.POWER_MAX_LEVEL
        self.assertGreaterEqual(r.power, G.MAX_GRIME)
        g.room.grime[1][1] = G.MAX_GRIME
        g._touch(1, 1, r.power)
        self.assertEqual(g.room.grime[1][1], 0)

    def test_stats_are_per_roomba_and_scaled_by_type(self):
        g = new_game()
        g.money = 1e9
        g.best_room = G.MAX_ROOM_LEVEL
        for key in (G.BOOMBA, G.JUUMBA):
            self.assertTrue(g.buy_roomba(key)[0])
        std, boomba, juumba = g.roombas
        self.assertTrue(g.buy_upgrade(boomba, G.SPEED)[0])
        self.assertEqual((std.speed_level, boomba.speed_level, juumba.speed_level), (0, 1, 0))
        self.assertGreater(boomba.speed, std.speed)
        self.assertLess(juumba.speed, std.speed)
        for r in g.roombas:
            self.assertGreaterEqual(r.power, G.MIN_CLEAN_PER_TOUCH)

    def test_each_type_only_offers_its_own_upgrades(self):
        g = new_game()
        g.money = 1e9
        g.best_room = G.MAX_ROOM_LEVEL
        std = g.roombas[0]
        for key in (G.BOOMBA, G.JUUMBA):
            g.buy_roomba(key)
        boomba, juumba = g.roombas[1:]
        for r, key, ok in ((boomba, G.POWER, False), (boomba, G.AOE_SIZE, True),
                           (juumba, G.AOE_SIZE, False), (juumba, G.REDIRECT, True),
                           (std, G.REDIRECT, False), (std, G.POWER, True)):
            self.assertEqual(g.buy_upgrade(r, key)[0], ok, (r.type, key))
            self.assertEqual(g.upgrade_maxed(r, key), key not in r.upgrades, (r.type, key))

    def test_every_tile_a_roomba_covers_is_cleaned_and_others_are_left_alone(self):
        for type_key in (G.STANDARD, G.JUUMBA):     # boombas also clean beyond their footprint
            g = game_with(type_key, seed=4)
            g.room.grime_rate = 0
            for x, y in g.room.open_cells:
                g.room.grime[y][x] = G.MAX_GRIME
            g.roombas.clear()
            g.spawn_roomba(type_key)
            covered = set(g.footprint(g.roombas[0]))
            for _ in range(1200):
                g.update(0.05)
                covered.update(g.footprint(g.roombas[0]))
            self.assertGreater(len(covered), 50)
            for x, y in g.room.open_cells:
                level = G.grime_level(g.room.grime[y][x])
                if (x, y) in covered:
                    self.assertLessEqual(level, 3, (type_key, x, y))
                else:
                    self.assertEqual(level, 4, (type_key, x, y))

    def test_placing_a_roomba_cleans_underneath_but_pays_nothing(self):
        g = new_game()
        g.money = 1000
        g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
        before = g.lifetime_earned
        g.buy_roomba()
        new = g.roombas[-1]
        self.assertTrue(all(g.room.grime[y][x] < G.MAX_GRIME for x, y in g.footprint(new)))
        self.assertEqual(g.lifetime_earned, before)

    def test_touch_rate_estimate_is_realistic(self):
        g = G.Game(seed=9, width=79, height=21)
        g.room.grime_rate = 0
        g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
        e0 = g.lifetime_earned
        g.update(120)
        grime_per_sec = (g.lifetime_earned - e0) / G.VALUE_PER_GRIME / 120
        rate = g.touch_rate(g.roombas[0])
        self.assertGreater(grime_per_sec, 0.5 * rate)
        self.assertLess(grime_per_sec, 1.2 * rate)


class RoomGenerationTests(unittest.TestCase):
    def test_terminal_size_is_clamped_and_fits(self):
        w, h = G.room_size_for_terminal(80, 24)
        self.assertLessEqual(w, 80)
        self.assertLessEqual(h, 24)
        self.assertEqual(G.room_size_for_terminal(10, 5), (G.MIN_ROOM_W, G.MIN_ROOM_H))
        self.assertEqual(G.room_size_for_terminal(900, 900), (G.MAX_ROOM_W, G.MAX_ROOM_H))

    def test_generated_room_matches_requested_size_and_is_fully_reachable(self):
        for seed in range(5):
            for cols, rows in ((80, 24), (120, 40), (40, 14), (200, 60)):
                w, h = G.room_size_for_terminal(cols, rows)
                g = G.Game(seed=seed, width=w, height=h)
                self.assertEqual((g.room.width, g.room.height), (w, h))
                # Even the biggest roomba type reaches every open tile.
                g.best_room = G.MAX_ROOM_LEVEL
                g.new_room(w, h, cause="test")
                g.roombas.clear()
                g.spawn_roomba(G.JUUMBA)
                big = g.roombas[0]
                covered = set()
                for ax, ay in reachable_anchors(g):
                    covered.update((ax + i, ay + j) for i in range(big.width) for j in range(big.height))
                self.assertEqual(covered, set(g.room.open_cells), (seed, cols, rows))

    def test_new_room_keeps_progress_and_replaces_layout(self):
        g = new_game()
        g.money = 1e6
        g.buy_roomba()
        g.buy_upgrade(g.roombas[1], G.SPEED)
        money = g.money
        old = g.room
        g.new_room(100, 30)
        self.assertIsNot(g.room, old)
        self.assertEqual((g.room.width, g.room.height), (100, 30))
        self.assertEqual(g.money, money)
        self.assertEqual([r.speed_level for r in g.roombas], [0, 1])
        self.assertGreater(g.roombas[1].invested, 0)
        self.assertEqual(len(g.roombas), 2)
        cells = [c for r in g.roombas for c in g.footprint(r)]
        self.assertFalse(any(g.room.is_solid(*c) for c in cells))
        g.update(5)


class EconomyTests(unittest.TestCase):
    def test_cleaning_earns_money_and_removes_grime(self):
        g = new_game()
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = 1.0  # leave headroom so regrowth is never capped
        before = g.room.total_grime()
        g.update(20)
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
        r = g.roombas[0]
        ok, _ = g.buy_upgrade(r, G.SPEED)
        self.assertFalse(ok)
        g.money = 1000
        cost = g.upgrade_cost(r, G.SPEED)
        self.assertTrue(g.buy_upgrade(r, G.SPEED)[0])
        self.assertEqual(r.speed_level, 1)
        self.assertAlmostEqual(g.money, 1000 - cost)
        self.assertGreater(g.upgrade_cost(r, G.SPEED), cost)
        roomba_cost = g.roomba_cost()
        self.assertTrue(g.buy_roomba()[0])
        self.assertEqual(len(g.roombas), 2)
        self.assertAlmostEqual(g.money, 1000 - cost - roomba_cost)
        self.assertEqual(g.roombas[1].speed_level, 0)     # upgrades are per roomba

    def test_maxed(self):
        g = new_game()
        g.money = 1e12
        while not g.roombas_full():
            self.assertTrue(g.buy_roomba()[0])
        self.assertFalse(g.buy_roomba()[0])
        self.assertEqual(len(g.roombas), G.MAX_ROOMBAS)
        r = g.roombas[0]
        r.speed_level = G.SPEED_MAX_LEVEL
        self.assertTrue(g.upgrade_maxed(r, G.SPEED))
        self.assertFalse(g.buy_upgrade(r, G.SPEED)[0])

    def test_locked_types_unlock_by_best_room_reached(self):
        g = new_game()
        g.money = 1e9
        kind = G.ROOMBA_TYPES[G.BOOMBA]
        ok, msg = g.buy_roomba(G.BOOMBA)
        self.assertFalse(ok)
        self.assertIn(str(kind.unlock_room), msg)
        self.assertEqual(len(g.roombas), 1)
        g.set_room_level(kind.unlock_room)
        g.set_room_level(1)                 # going back down keeps the unlock
        self.assertTrue(g.type_unlocked(G.BOOMBA))
        self.assertTrue(g.buy_roomba(G.BOOMBA)[0])
        self.assertEqual(g.roombas[-1].type, G.BOOMBA)

    def test_selling_refunds_half_of_price_and_upgrades(self):
        g = new_game()
        g.money = 1e6
        price = g.roomba_cost()
        g.buy_roomba()
        r = g.roombas[1]
        upgrade = g.upgrade_cost(r, G.POWER)
        g.buy_upgrade(r, G.POWER)
        spent = price + upgrade
        self.assertEqual(r.invested, spent)
        money = g.money
        self.assertTrue(g.sell_roomba(r)[0])
        self.assertEqual(len(g.roombas), 1)
        self.assertAlmostEqual(g.money, money + G.SELL_REFUND * spent)
        self.assertFalse(g.sell_roomba(g.roombas[0])[0])
        self.assertEqual(len(g.roombas), 1)


class ProgressionTests(unittest.TestCase):
    def test_regrowth_rises_with_each_room(self):
        rates = [G.grime_rate_for_level(n) for n in range(1, 12)]
        self.assertEqual(rates, sorted(rates))
        self.assertEqual(len(set(rates)), len(rates))
        self.assertEqual(rates[0], G.BASE_GRIME_RATE)

    def test_threshold_rises_with_time_and_is_capped(self):
        self.assertAlmostEqual(G.progress_threshold(0), G.THRESHOLD_START)
        self.assertGreater(G.progress_threshold(60), G.progress_threshold(0))
        self.assertAlmostEqual(G.progress_threshold(10**6), G.THRESHOLD_MAX)

    def test_threshold_follows_time_in_level_and_resets_each_room(self):
        g = new_game()
        self.assertAlmostEqual(g.threshold, G.THRESHOLD_START)
        g.roombas.clear()
        g.update(120)
        self.assertAlmostEqual(g.level_time, 120)
        self.assertAlmostEqual(g.threshold, G.THRESHOLD_START + 2 * G.THRESHOLD_PER_MINUTE)
        g.set_room_level(2)
        self.assertEqual(g.level_time, 0)
        self.assertAlmostEqual(g.threshold, G.THRESHOLD_START)

    def test_level_time_persists_and_offline_counts(self):
        g = new_game()
        g.level_time = 321.0
        g2 = G.Game.from_dict(json.loads(json.dumps(g.to_dict())))
        self.assertEqual(g2.level_time, 321.0)
        g2.simulate_offline(1000)
        self.assertAlmostEqual(g2.level_time, 321.0 + 1000 * g2.settings.offline_rate / 100)

    def clear(self, g):
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = 0.0

    def test_room_advances_after_three_seconds_under_threshold(self):
        g = new_game()
        g.roombas.clear()
        g.room_size_provider = lambda: (90, 25)
        old_room = g.room
        self.clear(g)
        g.update(G.ADVANCE_SECONDS - 0.1)
        self.assertEqual(g.room_level, 1)
        self.assertAlmostEqual(g.advance_progress, G.ADVANCE_SECONDS - 0.1)
        g.update(0.2)
        self.assertEqual(g.room_level, 2)
        self.assertIsNot(g.room, old_room)
        self.assertEqual((g.room.width, g.room.height), (90, 25))
        self.assertEqual(g.room.grime_rate, G.grime_rate_for_level(2))
        self.assertGreater(g.grime_fraction(), 0.85)
        self.assertEqual(g.advance_progress, 0.0)
        self.assertGreaterEqual(len(g.roombas), 1)

    def test_advance_timer_drains_slowly_and_is_not_reset(self):
        g = new_game()
        g.roombas.clear()
        self.clear(g)
        g.update(2.0)
        for x, y in g.room.open_cells:
            g.room.grime[y][x] = G.MAX_GRIME
        self.assertFalse(g.can_advance())
        g.update(4.0)
        self.assertAlmostEqual(g.advance_progress, 2.0 - 4.0 * G.ADVANCE_DRAIN)
        g.update(100.0)
        self.assertEqual(g.advance_progress, 0.0)
        self.assertEqual(g.room_level, 1)

    def test_final_room_does_not_advance(self):
        g = new_game()
        g.set_room_level(G.MAX_ROOM_LEVEL)
        g.roombas.clear()
        self.clear(g)
        g.update(10 * G.ADVANCE_SECONDS)
        self.assertEqual(g.room_level, G.MAX_ROOM_LEVEL)
        self.assertFalse(g.can_advance())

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
            g.buy_upgrade(g.roombas[0], G.SPEED)
            g.debug_add_money(10)
            for _ in range(int(SNAPSHOT_INTERVAL * 2 / 0.5) + 2):
                g.update(0.5)
                log.tick()
            for x, y in g.room.open_cells:
                g.room.grime[y][x] = 0.0
            g.update(0.1)
            g.update(G.ADVANCE_SECONDS)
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

    def test_counters_are_consistent(self):
        g = new_game()
        g.update(60)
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
        self.assertAlmostEqual(eff, 600 * off.settings.offline_rate / 100)
        self.assertGreater(earned, 0)
        self.assertLess(earned, live.money)

    def test_offline_scales_with_power_and_roombas(self):
        results = []
        for roombas, power in ((1, 0), (1, 3), (3, 3)):
            g = new_game()
            for _ in range(roombas - 1):
                g.spawn_roomba()
            for r in g.roombas:
                r.power_level = power
            g.room.grime = [[G.MAX_GRIME] * g.room.width for _ in range(g.room.height)]
            results.append(g.simulate_offline(60)[0])
        self.assertLess(results[0], results[1])
        self.assertLess(results[1], results[2])

    def test_offline_cap_and_zero_rate(self):
        g = new_game()
        _, eff = g.simulate_offline(10 ** 9)
        self.assertAlmostEqual(eff, G.OFFLINE_CAP_SECONDS * g.settings.offline_rate / 100)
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
        g.buy_roomba()
        g.buy_upgrade(g.roombas[1], G.POWER)
        g.money, g.best_room = 1e6, G.MAX_ROOM_LEVEL
        g.buy_roomba(G.JUUMBA)
        g.buy_upgrade(g.roombas[2], G.REDIRECT)
        g.buy_roomba(G.BOOMBA)
        g.buy_upgrade(g.roombas[3], G.PULSE)
        g.buy_upgrade(g.roombas[3], G.COLLIDE)
        g.buy_upgrade(g.roombas[3], G.BUMP)
        g.settings.colors = False
        g.settings.fps = 10
        g.update(5)
        save_game(g, self.path)
        loaded, elapsed, note = load_game(self.path, now=time.time() + 100)
        self.assertIsNone(note)
        self.assertAlmostEqual(elapsed, 100, delta=2)
        self.assertAlmostEqual(loaded.money, g.money)
        self.assertEqual([(r.type, r.invested, *(r.level(k) for k in G.UPGRADES)) for r in loaded.roombas],
                         [(r.type, r.invested, *(r.level(k) for k in G.UPGRADES)) for r in g.roombas])
        self.assertEqual(loaded.best_room, g.best_room)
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

    def test_bad_room_rejected(self):
        data = new_game().to_dict()
        for bad in ({"width": 10 ** 6, "height": 20, "obstacles": []},
                    {"width": 62, "height": 20, "obstacles": [[0, 0, 5, 5]]},
                    {"width": 62, "height": 20, "obstacles": [[1, 1, "a", 2]]},
                    {"width": 62, "height": 20, "obstacles": "x"}):
            data["room"] = bad
            with self.assertRaises((ValueError, TypeError, KeyError)):
                G.Game.from_dict(data)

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
        data["roombas"] = [{"x": 0, "y": 0, "angle": 0, "type": "nope", "speed_level": 9999,
                            "power_level": -3, "invested": -5}] * 50  # inside a wall, duplicated
        data["settings"] = {"fps": 10 ** 9, "offline_rate": 100}
        data["room_level"] = 10 ** 9
        loaded = G.Game.from_dict(data)
        self.assertEqual(loaded.room_level, G.MAX_ROOM_LEVEL)
        self.assertEqual(loaded.money, 0)
        self.assertLessEqual(len(loaded.roombas), G.MAX_ROOMBAS)
        for r in loaded.roombas:
            self.assertEqual((r.type, r.speed_level, r.power_level, r.invested),
                             (G.STANDARD, G.SPEED_MAX_LEVEL, 0, 0))
        self.assertEqual(loaded.settings.fps, 60)
        self.assertEqual(loaded.settings.offline_rate, 20)
        for r in loaded.roombas:
            for c in loaded.footprint(r):
                self.assertFalse(loaded.room.is_solid(*c))

    def test_saves_with_global_upgrade_levels_still_load(self):
        data = new_game().to_dict()
        data["levels"] = {"speed": 4, "power": 2}
        data["roombas"] = [{"x": 3.0, "y": 3.0, "angle": 0.0}]
        del data["best_room"]
        loaded = G.Game.from_dict(data)
        self.assertEqual([(r.speed_level, r.power_level) for r in loaded.roombas], [(4, 2)])
        self.assertEqual(loaded.best_room, loaded.room_level)


if __name__ == "__main__":
    unittest.main()
