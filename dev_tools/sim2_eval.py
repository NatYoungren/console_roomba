#!/usr/bin/env python3
"""Score sim 2 purchase orders on the real game engine (parallel over seeds and room sizes).

    python dev_tools/sim2_eval.py                                 # score the current SIM2_ORDER
    python dev_tools/sim2_eval.py PSRPSS... sim1 --seeds 1 2 3 --sizes 131x50 80x30

Arguments are order codes (R/S/P letters, see console_roomba/sim.py) or the word `sim1` for the
naive baseline. Prints, per order and size, the mean over seeds of: avg (room score averaged over
the whole hour, the optimisation target), final (room score at the end), rooms reached, earned.
Room score = room level + fractional progress towards the clearable threshold.
"""

import argparse
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from console_roomba import game as G  # noqa: E402
from console_roomba import sim  # noqa: E402


def room_score(game):
    """Room level plus the fraction of the way from fresh-room grime to the clearable threshold."""
    start = sum(G.START_GRIME) / 2 / G.MAX_GRIME
    thr = game.threshold
    frac = (start - game.grime_fraction()) / max(1e-9, start - thr)
    return game.room_level + max(0.0, min(1.0, frac))


class Tracker:
    """`watch` callback: records the time-average of room_score (every 0.5 game seconds)."""

    def __init__(self):
        self.total, self.samples = 0.0, 0

    def __call__(self, game, fraction):
        self.total += room_score(game)
        self.samples += 1
        return True


def run_one(job):
    code, seed, size, duration = job
    tracker = Tracker()
    kwargs = dict(seed=seed, size=size, log_dir=None, duration=duration, watch=tracker)
    if code == "sim1":
        result = sim.run_sim1(**kwargs)
    else:
        result = sim.run_sim2(order=sim.parse_order(code), **kwargs)
    g = result["game"]
    return {"code": code, "seed": seed, "size": size, "score": room_score(g),
            "avg_score": tracker.total / max(1, tracker.samples),
            "room": g.room_level, "earned": g.lifetime_earned,
            "equip": (len(g.roombas), sum(r.speed_level for r in g.roombas),
                      sum(r.power_level for r in g.roombas))}


def evaluate(codes, seeds, sizes, duration=sim.SIM_DURATION, workers=None):
    jobs = [(c, s, z, duration) for c in codes for z in sizes for s in seeds]
    with Pool(workers or min(len(jobs), os.cpu_count() or 1)) as pool:
        rows = pool.map(run_one, jobs, chunksize=1)
    out = {}
    for r in rows:
        out.setdefault((r["code"], r["size"]), []).append(r)
    return out


def summarize(rows):
    n = len(rows)
    return {"score": sum(r["score"] for r in rows) / n,
            "avg_score": sum(r["avg_score"] for r in rows) / n, "room": sum(r["room"] for r in rows) / n,
            "earned": sum(r["earned"] for r in rows) / n,
            "equip": tuple(sum(r["equip"][i] for r in rows) / n for i in range(3)),
            "scores": [round(r["avg_score"], 2) for r in rows]}


def parse_size(text):
    w, h = text.lower().split("x")
    return int(w), int(h)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("orders", nargs="*", help="order codes or 'sim1' (default: current SIM2_ORDER)")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--sizes", nargs="+", default=["131x50"], help="e.g. 131x50 80x30")
    ap.add_argument("--duration", type=float, default=sim.SIM_DURATION)
    args = ap.parse_args(argv)
    codes = args.orders or [sim.SIM2_ORDER_CODE]
    sizes = [parse_size(s) for s in args.sizes]
    results = evaluate(codes, args.seeds, sizes, args.duration)
    print(f"{'order':32s} {'size':8s} {'avg':>6s} {'final':>6s} {'room':>5s} {'earned':>8s}  "
          f"{'roombas/sum S/sum P':>20s}  per-seed avg")
    for code in codes:
        for size in sizes:
            s = summarize(results[(code, size)])
            equip = "/".join(f"{v:.1f}" for v in s["equip"])
            print(f"{code[:32]:32s} {size[0]}x{size[1]:<4d} {s['avg_score']:6.2f} {s['score']:6.2f} {s['room']:5.1f} "
                  f"{s['earned']:8.0f}  {equip:>20s}  {s['scores']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
