"""Fast mean-field model of the game economy, used to plan the sim 2 purchase order.

The real engine moves roombas tile by tile (about a minute per simulated hour). This model tracks
only the room's mean grime per tile and applies the same mean-field cleaning rule the game uses
for offline progress (Game.simulate_offline), so one simulated hour takes a few milliseconds and
thousands of candidate purchase orders can be scored.

    income  = VALUE_PER_GRIME * removed grime / s
    removed = min(touches * min(power, mean_grime), grime * (1 - exp(-touches / tiles)))
    touches = roombas * speed * (2/pi) * (ROOMBA_H + ASPECT * ROOMBA_W)

Everything is read from console_roomba.game constants, so the model follows balance changes.
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from console_roomba import game as G  # noqa: E402

DT = 1.0
START_MEAN = sum(G.START_GRIME) / 2


def costs():
    """Price tables per item level, straight from Game.cost's formulas."""
    return {
        G.ROOMBA: [round(100 * 2.4 ** (n - 1)) for n in range(1, G.MAX_ROOMBAS)],      # n -> n+1
        G.SPEED: [round(25 * 1.6 ** lvl) for lvl in range(G.SPEED_MAX_LEVEL)],
        G.POWER: [round(30 * 2.4 ** lvl) for lvl in range(G.POWER_MAX_LEVEL)],
    }


def touch_rate(n, speed_level):
    speed = G.BASE_SPEED + G.SPEED_STEP * speed_level
    return n * speed * (2 / math.pi) * (G.ROOMBA_H + G.ASPECT * G.ROOMBA_W)


def progress_score(room, mean, level_time):
    """Room level plus the cleared share of the way from fresh-room grime to the threshold."""
    start = START_MEAN / G.MAX_GRIME
    thr = G.progress_threshold(level_time)
    frac = (start - mean / G.MAX_GRIME) / max(1e-9, start - thr)
    return room + max(0.0, min(1.0, frac))


def simulate(order, tiles, duration=3600.0, dt=DT, trace=None, naive=False, eff=1.0):
    """Play `duration` game seconds. `order` is a list of G.ROOMBA / G.SPEED / G.POWER buys.

    Policy (same as sim 2): buy the room as soon as it is clearable and affordable; buy the next
    item of `order` as soon as affordable (never skipping ahead). Returns a dict; `score` is the
    room level reached plus the fractional progress at the end, `avg_score` that score averaged
    over the whole run (rewards reaching rooms early; the objective used for the search).
    `naive=True` ignores `order` and plays sim 1's policy (any affordable item, roomba > speed >
    power), so the model can be checked against the real naive sim. `eff` scales the touch rate
    (calibrated against real runs: uneven grime makes real touches less productive).
    """
    price = costs()
    n, speed_lvl, power_lvl = 1, 0, 0
    nxt = 0
    room, mean, level_time, money, earned = 1, START_MEAN, 0.0, 0.0, 0.0
    times = []              # (play_time, item) per purchase
    room_times = [0.0]      # entry time of each room
    area = 0.0
    t = 0.0
    while t < duration - 1e-9:
        step = min(dt, duration - t)
        # purchases (room first, then the next item in order)
        while True:
            thr = G.progress_threshold(level_time)
            if (room < G.MAX_ROOM_LEVEL and mean / G.MAX_GRIME < thr
                    and money >= round(G.ROOM_COST_BASE * G.ROOM_COST_GROWTH ** (room - 1))):
                money -= round(G.ROOM_COST_BASE * G.ROOM_COST_GROWTH ** (room - 1))
                room += 1
                mean, level_time = START_MEAN, 0.0
                room_times.append(t)
                continue
            levels = {G.ROOMBA: n - 1, G.SPEED: speed_lvl, G.POWER: power_lvl}
            if naive:
                maxes = {G.ROOMBA: G.MAX_ROOMBAS - 1, G.SPEED: G.SPEED_MAX_LEVEL,
                         G.POWER: G.POWER_MAX_LEVEL}
                pick = next((k for k in (G.ROOMBA, G.SPEED, G.POWER)
                             if levels[k] < maxes[k] and money >= price[k][levels[k]]), None)
            else:
                pick = order[nxt] if nxt < len(order) else None
            if pick is not None:
                item = pick
                lvl = levels[item]
                cost = price[item][lvl]
                if money >= cost:
                    money -= cost
                    if item == G.ROOMBA:
                        n += 1
                    elif item == G.SPEED:
                        speed_lvl += 1
                    else:
                        power_lvl += 1
                    nxt += 1
                    times.append((t, item))
                    continue
            break
        rate = G.grime_rate_for_level(room)
        mean = min(G.MAX_GRIME, mean + rate * step)
        touches = touch_rate(n, speed_lvl) * step * eff
        power = G.BASE_POWER + G.POWER_STEP * power_lvl
        total = mean * tiles
        removed = min(touches * min(power, mean), total * (1 - math.exp(-touches / tiles)))
        mean -= removed / tiles
        gain = removed * G.VALUE_PER_GRIME
        money += gain
        earned += gain
        level_time += step
        t += step
        area += step * progress_score(room, mean, level_time)
        if trace is not None:
            trace.append((t, room, mean, money, earned, n, speed_lvl, power_lvl))
    return {"room": room, "score": progress_score(room, mean, level_time),
            "avg_score": area / duration, "earned": earned, "money": money,
            "equipment": (n, speed_lvl, power_lvl), "bought": nxt, "total": len(order),
            "purchase_times": times, "room_times": room_times}


# --- order search ----------------------------------------------------------------------
BASE_COUNTS = {G.ROOMBA: G.MAX_ROOMBAS - 1, G.SPEED: G.SPEED_MAX_LEVEL, G.POWER: G.POWER_MAX_LEVEL}


def objective(order, scenarios, eff):
    """Mean over scenarios (tile counts) of time-averaged room score, plus a tiny earnings tie-breaker."""
    total = 0.0
    for tiles in scenarios:
        r = simulate(order, tiles, eff=eff)
        total += r["avg_score"] + r["earned"] * 1e-7
    return total / len(scenarios)


def greedy_order(weights=None):
    """Seed order: repeatedly buy the item with the lowest cost per relative capacity gain.

    `weights` (item -> factor, default 1) scales an item's effective cost: <1 buys it earlier.
    """
    w = {G.ROOMBA: 1.0, G.SPEED: 1.0, G.POWER: 1.0}
    w.update(weights or {})
    price = costs()
    n, s, p = 1, 0, 0
    out = []

    def cap(n, s, p):
        return touch_rate(n, s) * (G.BASE_POWER + G.POWER_STEP * p)
    while n < G.MAX_ROOMBAS or s < G.SPEED_MAX_LEVEL or p < G.POWER_MAX_LEVEL:
        cands = []
        if n < G.MAX_ROOMBAS:
            cands.append((w[G.ROOMBA] * price[G.ROOMBA][n - 1] / (cap(n + 1, s, p) / cap(n, s, p) - 1), G.ROOMBA))
        if s < G.SPEED_MAX_LEVEL:
            cands.append((w[G.SPEED] * price[G.SPEED][s] / (cap(n, s + 1, p) / cap(n, s, p) - 1), G.SPEED))
        if p < G.POWER_MAX_LEVEL:
            cands.append((w[G.POWER] * price[G.POWER][p] / (cap(n, s, p + 1) / cap(n, s, p) - 1), G.POWER))
        item = min(cands)[1]
        out.append(item)
        n, s, p = n + (item == G.ROOMBA), s + (item == G.SPEED), p + (item == G.POWER)
    return out


def hill_climb(order, scenarios, eff, max_passes=50):
    """Best-improvement local search over 'move one purchase to another position'."""
    best, best_val = list(order), objective(order, scenarios, eff)
    for _ in range(max_passes):
        improved = False
        for i in range(len(best)):
            for j in range(len(best)):
                if i == j:
                    continue
                cand = list(best)
                cand.insert(j, cand.pop(i))
                if cand == best:
                    continue
                val = objective(cand, scenarios, eff)
                if val > best_val + 1e-9:
                    best, best_val, improved = cand, val, True
        if not improved:
            break
    return best, best_val


def search(scenarios, eff, restarts=6, seed=0):
    import random
    rng = random.Random(seed)
    seeds = [greedy_order()]
    for _ in range(restarts - 1):
        o = list(seeds[0])
        for _ in range(12):
            i, j = rng.randrange(len(o)), rng.randrange(len(o))
            o.insert(j, o.pop(i))
        seeds.append(o)
    results = [hill_climb(o, scenarios, eff) for o in seeds]
    return max(results, key=lambda r: r[1])


def order_str(order):
    return "".join(k[0].upper() for k in order)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Plan the sim 2 purchase order with the mean-field model.")
    ap.add_argument("--size", nargs=2, type=int, default=[131, 50], metavar=("W", "H"),
                    help="room size to model (default: the sim default)")
    ap.add_argument("--eff", type=float, default=0.78,
                    help="touch-effectiveness calibration (0.78 fits the real naive sim)")
    ap.add_argument("--search", action="store_true",
                    help="also hill-climb from the greedy order (slow; see caveat in the README)")
    args = ap.parse_args(argv)

    from console_roomba import sim
    tiles = len(G.Game(seed=1, width=args.size[0], height=args.size[1]).room.open_cells)
    greedy = greedy_order()
    print(f"room {args.size[0]}x{args.size[1]} ({tiles} open tiles), eff {args.eff}")
    rows = [("naive (sim 1)", simulate([], tiles, eff=args.eff, naive=True)),
            ("greedy", simulate(greedy, tiles, eff=args.eff)),
            ("current SIM2_ORDER", simulate(sim.SIM2_ORDER, tiles, eff=args.eff))]
    print(f"{'order':20s} {'avg':>6s} {'final':>6s} {'earned':>8s}")
    for name, r in rows:
        print(f"{name:20s} {r['avg_score']:6.2f} {r['score']:6.2f} {r['earned']:8.0f}")
    print(f"greedy order:      {order_str(greedy)}")
    print(f"current SIM2_ORDER: {sim.SIM2_ORDER_CODE}"
          f"{'  (matches greedy)' if order_str(greedy) == sim.SIM2_ORDER_CODE else '  (differs from greedy)'}")
    if args.search:
        best, val = hill_climb(greedy, [tiles], args.eff)
        print(f"model-optimal:     {order_str(best)}  (objective {val:.3f})")
        print("note: model-optimal orders can score worse than greedy on the real engine; "
              "verify with dev_tools/sim2_eval.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
