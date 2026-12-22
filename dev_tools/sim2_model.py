"""Fast mean-field model of the game economy, used to plan the sim 2 purchase order.

The real engine moves roombas tile by tile (about a minute per simulated hour). This model tracks
only the room's mean grime per tile and applies the same mean-field cleaning rule the game uses
for offline progress (Game.simulate_offline), so one simulated hour takes a few milliseconds and
thousands of candidate purchase orders can be scored.

    income  = VALUE_PER_GRIME * removed grime / s
    removed = min(sum_i touches_i * min(power_i, mean_grime), grime * (1 - exp(-touches / tiles)))
    touches_i = speed_i * (2/pi) * (ROOMBA_H + ASPECT * ROOMBA_W)      touches = sum_i touches_i

Every roomba has its own speed and power level, bought as in sim.OrderedBuyer: R buys a roomba,
S / P raise that stat one level on every roomba owned at that moment (a tier). Everything is read
from console_roomba.game constants, so the model follows balance changes (standard roombas only).
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from console_roomba import game as G  # noqa: E402

DT = 1.0
START_MEAN = sum(G.START_GRIME) / 2


MAX_LEVEL = G.UPGRADE_MAX_LEVEL


def costs():
    """Price tables, mirroring Game.roomba_cost / Game.upgrade_cost: roomba[n-1] buys roomba
    n+1 when n are owned; speed/power[level] raise one roomba from `level`."""
    def upgrade(key):
        base, growth = G.UPGRADE_COST[key]
        return [round(base * growth ** lvl) for lvl in range(MAX_LEVEL[key])]
    return {
        G.ROOMBA: [round(G.ROOMBA_BASE_COST * G.ROOMBA_COST_GROWTH ** (n - 1))
                   for n in range(1, G.MAX_ROOMBAS)],
        G.SPEED: upgrade(G.SPEED), G.POWER: upgrade(G.POWER),
    }


def touch_rate(speed_level):
    """Tiles newly touched per second by one roomba (Game.touch_rate)."""
    speed = G.BASE_SPEED + G.SPEED_STEP * speed_level
    return speed * (2 / math.pi) * (G.ROOMBA_H + G.ASPECT * G.ROOMBA_W)


def clean_power(power_level):
    return min(G.MAX_GRIME, G.BASE_POWER + G.POWER_STEP * power_level)


def capacity(roombas):
    """Grime/s the roombas could remove: sum of touch rate * power; roombas = [[speed, power]]."""
    return sum(touch_rate(s) * clean_power(p) for s, p in roombas)


_STAT = {G.SPEED: 0, G.POWER: 1}      # index into a roomba's [speed level, power level]


def tier(roombas, item):
    """Indices a letter S / P raises: every roomba not yet maxed in that stat."""
    k = _STAT[item]
    return [i for i, r in enumerate(roombas) if r[k] < MAX_LEVEL[item]]


def purchase_cost(price, roombas, item, i):
    if item == G.ROOMBA:
        return price[G.ROOMBA][len(roombas) - 1]
    return price[item][roombas[i][_STAT[item]]]


def naive_candidates(roombas):
    """Sim 1's options in priority order; upgrades go to the roomba with the lowest level."""
    out = [(G.ROOMBA, None)] if len(roombas) < G.MAX_ROOMBAS else []
    for item in (G.SPEED, G.POWER):
        open_ = tier(roombas, item)
        if open_:
            out.append((item, min(open_, key=lambda j: roombas[j][_STAT[item]])))
    return out


def progress_score(room, mean, level_time):
    """Room level plus the cleared share of the way from fresh-room grime to the threshold."""
    start = START_MEAN / G.MAX_GRIME
    thr = G.progress_threshold(level_time)
    frac = (start - mean / G.MAX_GRIME) / max(1e-9, start - thr)
    return room + max(0.0, min(1.0, frac))


def simulate(order, tiles, duration=3600.0, dt=DT, trace=None, naive=False, eff=1.0):
    """Play `duration` game seconds. `order` is a list of G.ROOMBA / G.SPEED / G.POWER buys.

    Policy (same as sim 2): the room advances once the mean grime has stayed under the threshold
    long enough to fill the room timer (as in Game.update); buy the next item of `order` as soon
    as affordable (never skipping ahead). Returns a dict; `score` is the
    room level reached plus the fractional progress at the end, `avg_score` that score averaged
    over the whole run (rewards reaching rooms early; the objective used for the search).
    `naive=True` ignores `order` and plays sim 1's policy (any affordable item, roomba > speed >
    power; upgrades go to the roomba with the lowest level), so the model can be checked against
    the real naive sim. `eff` scales the touch rate (calibrated against real runs: uneven grime
    makes real touches less productive).
    """
    price = costs()
    roombas = [[0, 0]]      # [speed level, power level] per roomba
    queue = []              # pending (item, roomba index) of the current order letter
    nxt = 0
    room, mean, level_time, money, earned = 1, START_MEAN, 0.0, 0.0, 0.0
    advance = 0.0           # room timer, seconds
    times = []              # (play_time, item) per purchase
    room_times = [0.0]      # entry time of each room
    area = 0.0
    t = 0.0
    changed = True
    while t < duration - 1e-9:
        step = min(dt, duration - t)
        while True:
            if naive:
                pick = next((c for c in naive_candidates(roombas)
                             if money >= purchase_cost(price, roombas, *c)), None)
            else:
                if not queue and nxt < len(order):
                    item = order[nxt]
                    nxt += 1
                    queue = [(item, None)] if item == G.ROOMBA else \
                        [(item, i) for i in tier(roombas, item)]
                    continue
                pick = queue[0] if queue else None
            if pick is None or money < purchase_cost(price, roombas, *pick):
                break
            item, i = pick
            money -= purchase_cost(price, roombas, item, i)
            if item == G.ROOMBA:
                roombas.append([0, 0])
            else:
                roombas[i][_STAT[item]] += 1
            if not naive:
                queue.pop(0)
            times.append((t, item))
            changed = True
        if changed:
            rates = [(touch_rate(s) * eff, clean_power(p)) for s, p in roombas]
            rate_sum = sum(r for r, _ in rates)
            changed = False
        rate = G.grime_rate_for_level(room)
        mean = min(G.MAX_GRIME, mean + rate * step)
        touches = rate_sum * step
        total = mean * tiles
        removed = min(sum(r * step * min(p, mean) for r, p in rates),
                      total * (1 - math.exp(-touches / tiles)))
        mean -= removed / tiles
        gain = removed * G.VALUE_PER_GRIME
        money += gain
        earned += gain
        level_time += step
        t += step
        if room < G.MAX_ROOM_LEVEL and mean / G.MAX_GRIME < G.progress_threshold(level_time):
            advance += step
        else:
            advance = max(0.0, advance - step * G.ADVANCE_DRAIN)
        if advance >= G.ADVANCE_SECONDS:
            room += 1
            mean, level_time, advance = START_MEAN, 0.0, 0.0
            room_times.append(t)
        area += step * progress_score(room, mean, level_time)
        if trace is not None:
            trace.append((t, room, mean, money, earned, len(roombas),
                          sum(r[0] for r in roombas), sum(r[1] for r in roombas)))
    return {"room": room, "score": progress_score(room, mean, level_time),
            "avg_score": area / duration, "earned": earned, "money": money,
            "equipment": (len(roombas), sum(r[0] for r in roombas), sum(r[1] for r in roombas)),
            "bought": len(times), "total": len(order),
            "purchase_times": times, "room_times": room_times}


BASE_COUNTS = {G.ROOMBA: G.MAX_ROOMBAS - 1, G.SPEED: G.SPEED_MAX_LEVEL, G.POWER: G.POWER_MAX_LEVEL}


def objective(order, scenarios, eff):
    """Mean over scenarios (tile counts) of time-averaged room score, plus a tiny earnings tie-breaker."""
    total = 0.0
    for tiles in scenarios:
        r = simulate(order, tiles, eff=eff)
        total += r["avg_score"] + r["earned"] * 1e-7
    return total / len(scenarios)


def greedy_order(weights=None):
    """Seed order: repeatedly buy the letter with the lowest cost per relative capacity gain.

    A letter S / P costs a whole tier (one upgrade on every roomba not yet maxed).
    `weights` (item -> factor, default 1) scales an item's effective cost: <1 buys it earlier.
    """
    w = {G.ROOMBA: 1.0, G.SPEED: 1.0, G.POWER: 1.0}
    w.update(weights or {})
    price = costs()
    roombas = [[0, 0]]
    left = dict(BASE_COUNTS)
    out = []
    while any(left.values()):
        cap = capacity(roombas)
        cands = []
        for item in left:
            if not left[item]:
                continue
            nxt = [list(r) for r in roombas]
            if item == G.ROOMBA:
                cost = price[G.ROOMBA][len(roombas) - 1]
                nxt.append([0, 0])
            else:
                idx = tier(roombas, item)
                cost = sum(price[item][roombas[i][_STAT[item]]] for i in idx)
                for i in idx:
                    nxt[i][_STAT[item]] += 1
            gain = capacity(nxt) / cap - 1
            if gain > 0:
                cands.append((w[item] * cost / gain, item, nxt))
        _, item, roombas = min(cands, key=lambda c: c[:2])
        out.append(item)
        left[item] -= 1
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
