"""Scripted, headless simulations used as repeatable balance baselines.

Sim 1 ("naive"): no UI, no real-time pacing. Every tick the bot buys whatever it can afford,
choosing in a fixed priority order (new room > new roomba > speed > power), then the game
advances by one fixed step. It stops after one simulated hour. The game RNG is the only source
of randomness, so the same seed, room size and constants reproduce the same run exactly.
"""

import sys

from . import game as G
from .gamelog import GameLogger

SIM_DT = 0.05                       # game seconds per tick (also the physics step)
SIM1_DURATION = 3600.0              # one simulated hour
WATCH_EVERY = 10                    # ticks between watch() calls (0.5 game seconds)
DEFAULT_SEED = 1
DEFAULT_SIZE = (131, 50)            # matches a full-screen terminal; fixed so runs are comparable
# Tie-breaker when several purchases are affordable: first match wins, then re-evaluate.
BUY_PRIORITY = (G.ROOM, G.ROOMBA, G.SPEED, G.POWER)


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


def run_sim1(seed=DEFAULT_SEED, size=DEFAULT_SIZE, log_dir=None, progress=None,
             duration=SIM1_DURATION, watch=None):
    """Run the naive baseline.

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
        meta = {"id": 1, "name": "naive", "seed": seed, "width": width, "height": height,
                "duration_s": duration, "dt": SIM_DT, "buy_priority": list(BUY_PRIORITY)}
        logger = GameLogger(game, log_dir, prefix=log_prefix(1, seed, width, height), meta=meta)
        logger.start()

    ticks = int(round(duration / SIM_DT))
    purchases = 0
    aborted = False
    try:
        for i in range(ticks):
            purchases += buy_everything(game)
            game.update(SIM_DT)
            if logger:
                logger.tick()
            if progress and i % 200 == 0:
                progress(i / ticks, f"room {game.room_level}")
            if watch and i % WATCH_EVERY == 0 and watch(game, i / ticks) is False:
                aborted = True
                break
        if not aborted:
            purchases += buy_everything(game)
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


SIMS = {1: run_sim1}
