"""Scripted, headless simulations used as repeatable balance baselines.

Both sims have no UI and no real-time pacing; the game advances in fixed steps and stops after
one simulated hour. The game RNG is the only source of randomness, so the same seed, room size
and constants reproduce the same run exactly.

Sim 1 ("naive"): every tick the bot buys whatever it can afford, choosing in a fixed priority
order (new room > new roomba > speed > power).

Sim 2 ("ordered"): rooms are bought the moment they are clearable and affordable; everything else
is bought strictly in the hardcoded SIM2_ORDER (waiting for money rather than skipping ahead).
The order was planned with dev_tools/sim2_model.py and checked against the real engine.
"""

import sys

from . import game as G
from .gamelog import GameLogger

SIM_DT = 0.05                       # game seconds per tick (also the physics step)
SIM_DURATION = 3600.0               # one simulated hour
WATCH_EVERY = 10                    # ticks between watch() calls (0.5 game seconds)
DEFAULT_SEED = 1
DEFAULT_SIZE = (131, 50)            # matches a full-screen terminal; fixed so runs are comparable
# Tie-breaker when several purchases are affordable: first match wins, then re-evaluate.
BUY_PRIORITY = (G.ROOM, G.ROOMBA, G.SPEED, G.POWER)

# Sim 2 purchase order, one letter per purchase: R = next roomba, S = next speed level,
# P = next power level (levels within an item are always bought in ascending order).
# Rule behind it: always buy the item with the lowest price per % of cleaning capacity gained
# (capacity = roombas * speed * power). On the real engine this beat sim 1 by ~5% in time-averaged
# room progress (131x50; 3-6% at 80x30 and 40x16) and was indistinguishable from the best of
# 34 weighted variants, while orders tuned on the mean-field model scored worse than naive.
# Re-plan with dev_tools/sim2_model.py and dev_tools/sim2_eval.py after balance changes.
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


def buy_everything(game):
    """Spend money in BUY_PRIORITY order until nothing more can be bought. Returns the count."""
    bought = 0
    while True:
        for key in BUY_PRIORITY:
            if not game.is_maxed(key) and game.money >= game.cost(key) and game.buy(key)[0]:
                bought += 1
                break
        else:
            return bought


class OrderedBuyer:
    """Sim 2 policy: room as soon as it can be bought, then the next item of `order` only.

    If an item can never be bought for a reason other than money (e.g. no space for another
    roomba), it is skipped rather than stalling the run.
    """

    def __init__(self, order):
        self.order = tuple(order)
        self.index = 0

    def __call__(self, game):
        bought = 0
        while True:
            if game.can_advance() and not game.is_maxed(G.ROOM) and game.money >= game.cost(G.ROOM):
                if game.buy(G.ROOM)[0]:
                    bought += 1
                    continue
            if self.index >= len(self.order):
                return bought
            item = self.order[self.index]
            if game.is_maxed(item):
                self.index += 1
                continue
            if game.money < game.cost(item):
                return bought
            self.index += 1             # on failure (no space) the item is skipped
            if game.buy(item)[0]:
                bought += 1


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
    """Ordered baseline: rooms immediately, everything else in SIM2_ORDER (or `order`)."""
    order = SIM2_ORDER if order is None else tuple(order)
    code = "".join(next(c for c, v in LETTER_ITEM.items() if v == item) for item in order)
    return run_sim(2, "ordered", OrderedBuyer(order),
                   {"room_policy": "immediately", "order": code}, **kwargs)


SIMS = {1: run_sim1, 2: run_sim2}
