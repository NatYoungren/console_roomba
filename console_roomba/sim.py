"""Scripted, headless simulations used as repeatable balance baselines.

Both sims run without UI or real-time pacing and are fully determined by seed, room size and
constants.

Sim 1 ("naive"): buys whatever it can afford, in a fixed priority order
(roomba > speed > power; upgrades go to the roomba with the lowest level).

Sim 2 ("ordered"): buys strictly in SIM2_ORDER (waiting for money rather than skipping ahead).

Rooms advance on their own (see Game.update), so neither policy deals with them.
"""

import sys

from . import game as G
from .gamelog import GameLogger

SIM_DT = 0.05                       # game seconds per tick (also the physics step)
SIM_DURATION = 3600.0               # one simulated hour
WATCH_EVERY = 10                    # ticks between watch() calls
DEFAULT_SEED = 1
DEFAULT_SIZE = (131, 50)            # matches a full-screen terminal; fixed so runs are comparable
# Tie-breaker when several purchases are affordable: first match wins, then re-evaluate.
BUY_PRIORITY = (G.ROOMBA, G.SPEED, G.POWER)

# Sim 2 purchase order, one letter per step: R = next roomba, S = next speed level,
# P = next power level, the latter two for every roomba owned at that moment (see OrderedBuyer).
# Planned for global upgrade levels by always buying the item with the lowest price per % of
# cleaning capacity gained (capacity = roombas * speed * power); not re-planned since upgrades
# became per-roomba. Re-plan with dev_tools/sim2_model.py and dev_tools/sim2_eval.py.
SIM2_ORDER_CODE = "PRSPSRSPSSRPSSRPSSRPSSRSSRSS"
LETTER_ITEM = {"R": G.ROOMBA, "S": G.SPEED, "P": G.POWER}


def parse_order(code):
    """'PSR...' -> tuple of item keys. Raises ValueError unless it buys every upgrade exactly once."""
    try:
        order = tuple(LETTER_ITEM[c] for c in code)
    except KeyError as exc:
        raise ValueError(f"unknown order letter {exc}") from None
    want = {G.ROOMBA: G.MAX_ROOMBAS - 1, G.SPEED: G.SPEED_MAX_LEVEL, G.POWER: G.POWER_MAX_LEVEL}
    for item, count in want.items():
        if order.count(item) != count:
            raise ValueError(f"order must buy {count} x {item}, has {order.count(item)}")
    return order


SIM2_ORDER = parse_order(SIM2_ORDER_CODE)


def log_prefix(sim_id, seed, width, height):
    return f"sim{sim_id}_seed{seed}_wh{width}-{height}_"


def validate_size(width, height):
    if not (G.MIN_ROOM_W <= width <= G.MAX_ROOM_W and G.MIN_ROOM_H <= height <= G.MAX_ROOM_H):
        raise ValueError(f"room size must be {G.MIN_ROOM_W}-{G.MAX_ROOM_W} wide and "
                         f"{G.MIN_ROOM_H}-{G.MAX_ROOM_H} tall, got {width}x{height}")


def next_upgrade_target(game, key):
    """The roomba with the lowest `key` level that can still be upgraded (first on ties)."""
    open_ = [r for r in game.roombas if not game.upgrade_maxed(r, key)]
    return min(open_, key=lambda r: r.level(key), default=None)


def buy_everything(game):
    """Spend money in BUY_PRIORITY order until nothing more can be bought. Returns the count.

    Upgrades go to the roomba with the lowest level of that stat, so levels stay even.
    """
    bought = 0
    while True:
        for key in BUY_PRIORITY:
            if key == G.ROOMBA:
                ok = (not game.roombas_full() and game.money >= game.roomba_cost()
                      and game.buy_roomba()[0])
            else:
                r = next_upgrade_target(game, key)
                ok = (r is not None and game.money >= game.upgrade_cost(r, key)
                      and game.buy_upgrade(r, key)[0])
            if ok:
                bought += 1
                break
        else:
            return bought


class OrderedBuyer:
    """Sim 2 policy: only ever the next letter of `order`, waiting for money rather than
    skipping ahead.

    R buys a roomba. S / P raise that stat by one level on every roomba owned at that moment
    (one purchase each, in roomba order), so each letter is a whole tier. A purchase that can
    never succeed for a reason other than money (e.g. no space for another roomba) is skipped
    rather than stalling the run.
    """

    def __init__(self, order):
        self.order = tuple(order)
        self.index = 0
        self.queue = []             # pending (item, roomba or None) from the current letter

    def __call__(self, game):
        bought = 0
        while True:
            if not self.queue:
                if self.index >= len(self.order):
                    return bought
                item = self.order[self.index]
                self.index += 1
                if item == G.ROOMBA:
                    self.queue = [(item, None)]
                else:
                    self.queue = [(item, r) for r in game.roombas
                                  if not game.upgrade_maxed(r, item)]
                continue
            item, r = self.queue[0]
            cost = game.roomba_cost() if item == G.ROOMBA else game.upgrade_cost(r, item)
            if game.money < cost:
                return bought
            self.queue.pop(0)           # on failure (no space) the purchase is skipped
            ok = game.buy_roomba()[0] if item == G.ROOMBA else game.buy_upgrade(r, item)[0]
            bought += ok


class ProgressBar:
    """0-100% bar on `stream`: redraws in place on a terminal, else one line per 10%."""

    def __init__(self, stream=None, width=40):
        self.stream = stream or sys.stdout
        self.width = width
        self.tty = self.stream.isatty()
        self.last = -1

    def update(self, fraction, note=""):
        pct = int(max(0.0, min(1.0, fraction)) * 100)
        if pct == self.last:
            return
        self.last = pct
        if self.tty:
            filled = pct * self.width // 100
            self.stream.write(f"\r[{'#' * filled}{'-' * (self.width - filled)}] {pct:3d}% {note}\x1b[K")
            self.stream.flush()
        elif pct % 10 == 0:
            self.stream.write(f"{pct:3d}% {note}\n")
            self.stream.flush()

    def finish(self):
        if self.tty:
            self.stream.write("\n")
            self.stream.flush()


def run_sim(sim_id, name, buy, extra_meta=None, seed=DEFAULT_SEED, size=DEFAULT_SIZE,
            log_dir=None, progress=None, duration=SIM_DURATION, watch=None):
    """Shared run loop. `buy(game)` is the policy: called once per tick before the game steps.

    `progress(fraction, note)` is called as it advances (optional). `watch(game, fraction)` is
    called every WATCH_EVERY ticks for live display; it must only read the game, and returning
    False aborts the run (the log is still closed, but covers less than `duration`).

    Returns {"game", "log_path", "log_error", "purchases", "seed", "size", "duration",
    "aborted"}.
    """
    width, height = size
    validate_size(width, height)
    game = G.Game(seed=seed, width=width, height=height)
    logger = None
    if log_dir is not None:
        meta = {"id": sim_id, "name": name, "seed": seed, "width": width, "height": height,
                "duration_s": duration, "dt": SIM_DT}
        meta.update(extra_meta or {})
        logger = GameLogger(game, log_dir, prefix=log_prefix(sim_id, seed, width, height), meta=meta)
        logger.start()

    ticks = int(round(duration / SIM_DT))
    purchases = 0
    aborted = False
    try:
        for i in range(ticks):
            purchases += buy(game)
            game.update(SIM_DT)
            if logger:
                logger.tick()
            if progress and i % 200 == 0:
                progress(i / ticks, f"room {game.room_level}")
            if watch and i % WATCH_EVERY == 0 and watch(game, i / ticks) is False:
                aborted = True
                break
        if not aborted:
            purchases += buy(game)
            if progress:
                progress(1.0, f"room {game.room_level}")
            if watch:
                watch(game, 1.0)
    finally:
        if logger:
            logger.close()
    return {"game": game, "log_path": logger.path if logger else None,
            "log_error": logger.error if logger else None, "purchases": purchases,
            "seed": seed, "size": (width, height), "duration": duration, "aborted": aborted}


def run_sim1(**kwargs):
    """Naive baseline: buy anything affordable, room > roomba > speed > power."""
    return run_sim(1, "naive", buy_everything,
                   {"buy_priority": list(BUY_PRIORITY)}, **kwargs)


def run_sim2(order=None, **kwargs):
    """Ordered baseline: purchases strictly in SIM2_ORDER (or `order`)."""
    order = SIM2_ORDER if order is None else tuple(order)
    code = "".join(next(c for c, v in LETTER_ITEM.items() if v == item) for item in order)
    return run_sim(2, "ordered", OrderedBuyer(order), {"order": code}, **kwargs)


SIMS = {1: run_sim1, 2: run_sim2}
